"""What the person's own phone reports through Panopticon Link: notifications, and the phone's state
(power, screen, headphones, Bluetooth, Wi-Fi, media, apps, data use).

Authentication is the per-device token (Basic auth), as for the other senders. A repeat is stored once.
No postponed annotations here: FastAPI must see the real `Request` type."""
import base64
import datetime as dt
import hashlib
import json
import re

KINDS = ("notification", "notification_end", "power", "screen", "audio", "bluetooth", "wifi", "ringer", "airplane",
         "boot", "app", "media", "hinge", "data_use")
MAX_BODY = 4 * 1024 * 1024
MAX_EVENTS = 2000

# apps whose notification text is itself a secret: only that they notified is kept
PRIVATE_APPS = re.compile(r"authenticator|authy|aegis|2fa|otp|bitwarden|1password|keepass|lastpass|proton\.android\.pass|"
                          r"me\.proton\.android\.pass|proton\.android\.authenticator|dashlane", re.I)
CODE_WORDS = re.compile(r"\b(code|otp|passcode|pass code|password|verification|verify|one[- ]time|2fa|pin|sign[- ]?in|log[- ]?in|security)\b", re.I)
CODE = re.compile(r"\b(?:[A-Z]-)?\d(?:[ -]?\d){3,7}\b")
# Two steps, not one pattern with two "\S*" around the keywords: that backtracks quadratically on a long link with none.
LINK = re.compile(r"https?://\S+", re.I)
LINK_WORDS = re.compile(r"reset|verify|token|magic|confirm|auth", re.I)


def hide_links(text: str) -> str:
    """Links that can sign someone in or reset a password are replaced as a whole."""
    return LINK.sub(lambda m: "[link hidden]" if LINK_WORDS.search(m.group(0)) else m.group(0), text)


def redact(package: str, title: str, text: str) -> tuple[str, str]:
    """One-time codes and sign-in links do not belong in a database. The phone does this too."""
    if PRIVATE_APPS.search(package or ""):
        return "", "[hidden: password or sign-in app]"
    both = f"{title}\n{text}"
    if CODE_WORDS.search(both):
        title, text = CODE.sub("[code hidden]", title), CODE.sub("[code hidden]", text)
    return hide_links(title), hide_links(text)


def parse(payload) -> list[dict]:
    """Raises ValueError."""
    if not isinstance(payload, dict) or not isinstance(payload.get("events"), list) or len(payload["events"]) > MAX_EVENTS:
        raise ValueError(f"expected {{events: [...]}} with at most {MAX_EVENTS}")
    out = []
    for e in payload["events"]:
        try:
            ts = dt.datetime.fromisoformat(str(e["ts"]).replace("Z", "+00:00"))
            kind = e["kind"]
        except (KeyError, TypeError, ValueError):
            raise ValueError("each event needs kind and ts")
        if kind not in KINDS or ts.tzinfo is None or not 2000 <= ts.year <= 2100:
            raise ValueError("unknown kind, or a time without a zone")
        clean = lambda key, most: str(e.get(key) or "").replace("\x00", "")[:most]
        package, title, text = clean("package", 200), clean("title", 600), clean("text", 4000)
        if kind in ("notification", "media"):
            title, text = redact(package, title, text) if kind == "notification" else (title, text)
        data = e.get("data") if isinstance(e.get("data"), dict) else {}
        packed = json.dumps(data, sort_keys=True)[:4000]
        # a day's data use is re-sent as it grows: the same row is updated
        same = (kind, ts.isoformat(), package) if kind == "data_use" else (kind, ts.isoformat(), package, title, text, packed)
        out.append({"ts": ts, "kind": kind, "app": clean("app", 200), "package": package, "title": title, "body": text,
                    "data": packed if len(packed) < 4000 else "{}",
                    "dedupe": hashlib.sha256("\x1f".join(same).encode()).digest()})
    return out


INSERT = ("insert into phone_events (device, ts, kind, app, package, title, body, data, dedupe) values "
          "(%(device)s, %(ts)s, %(kind)s, %(app)s, %(package)s, %(title)s, %(body)s, %(data)s::jsonb, %(dedupe)s) "
          "on conflict (device, dedupe) do update set data = excluded.data where phone_events.kind = 'data_use'")


def day(conn, start: dt.datetime, end: dt.datetime) -> dict:
    """For the timeline: how many notifications, from which apps, the ones not already on the day as a
    message, email or call, and what played."""
    window = {"a": start, "b": end}
    apps = conn.execute(
        "select app, count(*) as total, count(*) filter (where copy_of is null) as only_here from phone_events "
        "where kind = 'notification' and ts >= %(a)s and ts < %(b)s group by app order by 2 desc limit 20", window).fetchall()
    notes = conn.execute(
        "select ts, app, title, body from phone_events where kind = 'notification' and copy_of is null "
        "and ts >= %(a)s and ts < %(b)s order by ts limit 400", window).fetchall()
    media = conn.execute(
        "select ts, app, title, body from phone_events where kind = 'media' and copy_of is null "
        "and ts >= %(a)s and ts < %(b)s order by ts limit 300", window).fetchall()
    states = conn.execute(
        "select ts, kind, app, title, body from phone_events where kind in ('power','bluetooth','wifi','audio','app','boot','airplane') "
        "and ts >= %(a)s and ts < %(b)s order by ts limit 500", window).fetchall()
    total = conn.execute("select count(*) as n, count(*) filter (where copy_of is not null) as copies from phone_events "
                         "where kind = 'notification' and ts >= %(a)s and ts < %(b)s", window).fetchone()
    return {"notifications": total["n"], "copies": total["copies"], "apps": apps, "list": notes, "media": media, "states": states}


def register(app, pg_dsn: str) -> None:
    import psycopg
    from fastapi import HTTPException, Request, Response

    @app.post("/api/ingest/phone")
    async def ingest_phone(request: Request):
        deny = Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="panopticon"'})
        scheme, _, value = request.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "basic":
            return deny
        try:
            token = base64.b64decode(value).decode().partition(":")[2]
        except Exception:
            return deny
        with psycopg.connect(pg_dsn) as conn:  # one transaction per batch
            dev = conn.execute("select id, name from devices where token_sha256=%s and (scopes is null or 'phone' = any(scopes))",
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
                cur.executemany(INSERT, [{**e, "device": dev[1]} for e in events])
            conn.execute("update devices set last_seen=now() where id=%s", (dev[0],))
        return {"stored": len(events)}
