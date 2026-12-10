"""Screen time: events pushed by the person's own computers and phone (ActivityWatch through
clients/windows/panopticon-aw-sync.ps1, or anything that posts the same shape, such as Tasker).

Authentication is the per-device token (Basic auth), as for OwnTracks and the health app. A repeat
updates in place: ActivityWatch keeps lengthening its newest event.
No postponed annotations here: FastAPI must see the real `Request` type."""
import base64
import datetime as dt
import hashlib
import json

# phone: app use reported without an away-from-keyboard watcher; unlock: a phone unlocked, a moment with no length
KINDS = ("window", "afk", "web", "phone", "unlock")
MAX_BODY = 8 * 1024 * 1024
MAX_EVENTS = 5000
LONGEST = 24 * 3600
HOME_SCREENS = ("One UI Home",)  # the phone's launcher: between apps, not using one (events are kept)


def parse(payload) -> list[dict]:
    """Raises ValueError. Apart from unlocks, events with no length say nothing and are dropped."""
    if not isinstance(payload, dict) or not isinstance(payload.get("events"), list) or len(payload["events"]) > MAX_EVENTS:
        raise ValueError(f"expected {{events: [...]}} with at most {MAX_EVENTS}")
    out = []
    for e in payload["events"]:
        try:
            start = dt.datetime.fromisoformat(str(e["start"]))
            seconds = float(e["duration"])
            kind = e["kind"]
        except (KeyError, TypeError, ValueError):
            raise ValueError("each event needs kind, start and duration")
        if kind not in KINDS or start.tzinfo is None or not 2000 <= start.year <= 2100:
            raise ValueError("unknown kind, or a start without a time zone")
        if kind == "unlock":
            seconds = 0.0
        elif not 0 < seconds <= LONGEST:
            continue
        text = lambda key, most: str(e.get(key) or "").replace("\x00", "")[:most]
        out.append({"kind": kind, "bucket": text("bucket", 120) or kind, "start": start, "duration": seconds,
                    "app": text("app", 200), "title": text("title", 600)})
    return out


def union(spans: list[tuple]) -> list[tuple]:
    out: list[list] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [tuple(s) for s in out]


def active(events: list[dict]) -> list[tuple]:
    """(app, device, start, end) of time actually at a screen. `events`: device, kind, start, duration,
    app. A window left in front counts only while that computer saw its person (kind afk, app not-afk)."""
    present: dict = {}
    watched = set()
    for e in events:
        if e["kind"] == "afk":
            watched.add(e["device"])
            if e["app"] == "not-afk":
                present.setdefault(e["device"], []).append((e["start"], e["start"] + dt.timedelta(seconds=e["duration"])))
    present = {d: union(s) for d, s in present.items()}
    out = []
    for e in events:
        if e["kind"] not in ("window", "phone") or (e["kind"] == "phone" and e["app"] in HOME_SCREENS):
            continue
        a, b = e["start"], e["start"] + dt.timedelta(seconds=e["duration"])
        if e["kind"] == "phone" or e["device"] not in watched:
            out.append((e["app"], e["device"], a, b))
            continue
        for x, y in present.get(e["device"], []):
            if x < b and y > a:
                out.append((e["app"], e["device"], max(a, x), min(b, y)))
    return out


def _part(spans: list[tuple], most: int) -> dict:
    apps: dict = {}
    for app, device, a, b in spans:
        apps[(app, device)] = apps.get((app, device), 0) + (b - a).total_seconds()
    total = sum((b - a).total_seconds() for a, b in union([(a, b) for *_, a, b in spans]))
    top = sorted(apps.items(), key=lambda kv: -kv[1])[:most]
    return {"seconds": round(total), "apps": [{"app": a, "device": d, "seconds": round(s)} for (a, d), s in top if s >= 30],
            "blocks": blocks(spans)}


def summary(events: list[dict], most: int = 15) -> dict:
    """Hours at a screen (two devices at once count once) and the longest-used apps, in all and split into
    `desktop` (computers: window and afk events) and `mobile` (the phone: phone events). Unlocks are the phone's."""
    out = _part(active(events), most)
    unlocks = sum(e["kind"] == "unlock" for e in events)
    out["desktop"] = _part(active([e for e in events if e["kind"] in ("window", "afk")]), most)
    out["mobile"] = _part(active([e for e in events if e["kind"] == "phone"]), most)
    out["unlocks"] = unlocks
    return out


def blocks(spans: list[tuple], pause: int = 300) -> list[dict]:
    """Stretches at a screen, breaks shorter than `pause` seconds included, each with its main apps."""
    out: list[dict] = []
    for app, _, a, b in sorted(spans, key=lambda s: s[2]):
        if out and (a - out[-1]["end"]).total_seconds() <= pause:
            out[-1]["end"] = max(out[-1]["end"], b)
        else:
            out.append({"start": a, "end": b, "apps": {}})
        out[-1]["apps"][app] = out[-1]["apps"].get(app, 0) + (b - a).total_seconds()
    return [{"start": s["start"], "end": s["end"], "apps": sorted(s["apps"], key=lambda k: -s["apps"][k])[:3]}
            for s in out if (s["end"] - s["start"]).total_seconds() >= 60]


def rows(conn, since: dt.datetime, until: dt.datetime) -> list[dict]:
    names = ("device", "kind", "start", "duration", "app")
    found = conn.execute("select device, kind, start_ts as start, duration_s::float8 as duration, app from screen_events "
                         "where start_ts >= %s and start_ts < %s and kind <> 'web'", (since, until)).fetchall()
    return [r if isinstance(r, dict) else dict(zip(names, r)) for r in found]


def register(app, pg_dsn: str) -> None:
    import psycopg
    from fastapi import HTTPException, Request, Response

    @app.post("/api/ingest/activity")
    async def ingest_activity(request: Request):
        deny = Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="panopticon"'})
        scheme, _, value = request.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "basic":
            return deny
        try:
            token = base64.b64decode(value).decode().partition(":")[2]
        except Exception:
            return deny
        with psycopg.connect(pg_dsn) as conn:  # one transaction per batch
            dev = conn.execute("select id, name from devices where token_sha256=%s and (scopes is null or 'activity' = any(scopes))",
                               (hashlib.sha256(token.encode()).digest(),)).fetchone()
            if not dev:
                return deny
            raw = bytearray()
            async for chunk in request.stream():
                raw += chunk
                if len(raw) > MAX_BODY:
                    raise HTTPException(413, "batch too large")
            try:
                events = parse(json.loads(bytes(raw)))
            except ValueError as exc:
                raise HTTPException(400, str(exc)[:300])
            with conn.cursor() as cur:
                cur.executemany(
                    "insert into screen_events (device, bucket, kind, start_ts, duration_s, app, title) values "
                    "(%(device)s, %(bucket)s, %(kind)s, %(start)s, %(duration)s, %(app)s, %(title)s) "
                    "on conflict (device, bucket, start_ts) do update set duration_s = greatest(screen_events.duration_s, "
                    "excluded.duration_s), app = excluded.app, title = excluded.title",
                    [{**e, "device": dev[1]} for e in events])
            conn.execute("update devices set last_seen=now() where id=%s", (dev[0],))
        return {"stored": len(events)}
