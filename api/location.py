"""Phase 1 routes: devices, OwnTracks ingest, day timeline, map layers, photo thumbnails."""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import os
import re
import secrets
import uuid
import zoneinfo

import duckdb
import httpx
import psycopg
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from psycopg.rows import dict_row

import activitywatch
import density
import mailbox
import money
import parsers
import personal
import phone
import recur
import tasks

IMMICH_URL = os.environ.get("IMMICH_URL", "").rstrip("/")
IMMICH_API_KEY = os.environ.get("IMMICH_API_KEY", "")
DEFAULT_TZ = os.environ.get("DEFAULT_TZ", "UTC")
MAIL_PARTS = os.environ.get("MAIL_PARTS", "/srv/personal-data/bronze/proton-mail/parsed/part-*.parquet")
# what a device token can be limited to: the ingest endpoints, one scope each
DEVICE_SCOPES = ("location", "health", "activity", "phone")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,39}$")
MAX_INGEST = 64 * 1024


def _zone(name: str | None) -> zoneinfo.ZoneInfo:
    try:
        return zoneinfo.ZoneInfo(name or DEFAULT_TZ)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        raise HTTPException(400, "unknown time zone")


def _range(start: str, end: str, tz: str | None) -> tuple[dt.datetime, dt.datetime, dt.date, dt.date]:
    try:
        a, b = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    except ValueError:
        raise HTTPException(400, "dates must be YYYY-MM-DD")
    if b < a or (b - a).days > 3660:
        raise HTTPException(400, "bad date range")
    zone = _zone(tz)
    return (dt.datetime.combine(a, dt.time(), zone),
            dt.datetime.combine(b + dt.timedelta(days=1), dt.time(), zone), a, b)


# derived visits carry the typed name already (the hourly analysis writes it); an imported visit keeps
# its own label underneath, so the name is looked up when read
VISIT = ("start_ts, end_ts, case when source = 'derived' then label else coalesce("
         "(select n.name from place_names n where ST_DWithin(n.geom, visits.geom, 200) "
         "order by ST_Distance(n.geom, visits.geom) limit 1), label) end as label, "
         "case when source = 'derived' then place_id end as place, "
         "ST_Y(geom::geometry) as lat, ST_X(geom::geometry) as lon")


def register(app: FastAPI, current_user, gold_db: str, pg_dsn: str) -> None:
    def pg():
        return psycopg.connect(pg_dsn, autocommit=True, row_factory=dict_row)

    def gold(sql: str, params: list) -> list[dict] | None:
        """None means the analytics database is unavailable (being rebuilt)."""
        try:
            con = duckdb.connect(gold_db, read_only=True)
        except duckdb.Error:
            return None
        try:
            cur = con.execute(sql, params)
            cols = [c[0] for c in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]
        except duckdb.Error:
            return None
        finally:
            con.close()

    def zoned(rows: list[dict] | None) -> list[dict] | None:
        """Analytics keeps UTC without saying so; a browser would take it for its own time."""
        for r in rows or []:
            t = r.get("timestamp_utc")
            if t is not None and t.tzinfo is None:
                r["timestamp_utc"] = t.replace(tzinfo=dt.timezone.utc)
        return rows

    # ----- devices (session required by the app middleware) -----
    @app.get("/api/devices")
    def devices():
        with pg() as conn:
            return conn.execute(
                "select d.id, d.name, d.kind, d.scopes, d.created_at, d.last_seen, "
                "(select count(*) from location_points p where p.device = d.name and p.source='owntracks') as points "
                "from devices d order by d.name").fetchall()

    @app.post("/api/devices")
    async def create_device(request: Request):
        body = await request.json()
        name = str(body.get("name", "")).strip()
        if not NAME_RE.match(name):
            raise HTTPException(400, "name: 1-40 letters, digits, space . _ -")
        scopes = body.get("scopes")
        if scopes is not None:  # none given: the token may send everything, as before scopes existed
            if not isinstance(scopes, list) or not scopes or not all(s in DEVICE_SCOPES for s in scopes):
                raise HTTPException(400, f"scopes: some of {', '.join(DEVICE_SCOPES)}")
            scopes = sorted(set(scopes))
        token = secrets.token_urlsafe(24)
        try:
            with pg() as conn:
                conn.execute("insert into devices (name, token_sha256, created_by, scopes) values (%s,%s,%s,%s)",
                             (name, hashlib.sha256(token.encode()).digest(), current_user(request)["username"], scopes))
        except psycopg.errors.UniqueViolation:
            raise HTTPException(409, "a device with that name exists")
        # shown once; only the hash is stored
        return JSONResponse({"name": name, "token": token, "scopes": scopes}, status_code=201, headers={"Cache-Control": "no-store"})

    @app.delete("/api/devices/{device_id}")
    def delete_device(device_id: int):
        with pg() as conn:
            conn.execute("delete from devices where id=%s", (device_id,))
        return Response(status_code=204)

    # ----- OwnTracks HTTP mode: Basic auth with the device name and token -----
    @app.post("/api/ingest/owntracks")
    async def ingest_owntracks(request: Request):
        deny = Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="panopticon"'})
        scheme, _, value = request.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "basic":
            return deny
        try:
            _, _, token = base64.b64decode(value).decode().partition(":")
        except Exception:
            return deny
        raw = b""
        with pg() as conn:
            dev = conn.execute("select id, name from devices where token_sha256=%s and (scopes is null or 'location' = any(scopes))",
                               (hashlib.sha256(token.encode()).digest(),)).fetchone()
            if not dev:
                return deny
            async for chunk in request.stream():
                raw += chunk
                if len(raw) > MAX_INGEST:
                    raise HTTPException(413)
            try:
                payload = json.loads(raw or b"null")
            except ValueError:
                raise HTTPException(400, "not JSON (OwnTracks payload encryption is not supported)")
            row = parsers.owntracks(payload) if isinstance(payload, dict) else None
            if row:
                conn.execute(
                    "insert into location_points (ts, geom, accuracy_m, altitude_m, speed_mps, battery_pct, source, device) "
                    "values (%(ts)s, ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326)::geography, %(accuracy_m)s, "
                    "%(altitude_m)s, %(speed_mps)s, %(battery_pct)s, 'owntracks', %(device)s) on conflict do nothing",
                    {**row, "device": dev["name"]})
            conn.execute("update devices set last_seen=now() where id=%s", (dev["id"],))
        return JSONResponse([])  # OwnTracks expects a JSON array

    # ----- timeline -----
    @app.get("/api/day")
    def day(date: str, tz: str | None = None):
        start, end, d, _ = _range(date, date, tz)
        with pg() as conn:
            window = {"a": start, "b": end}
            loc = conn.execute(
                # distance per recorder, then the longest: two recorders of one day must not add up
                "select coalesce(sum(n), 0)::bigint as points, min(first) as first, max(last) as last, "
                "coalesce(max(metres), 0) as metres from ("
                "select count(*) as n, min(ts) as first, max(ts) as last, "
                "ST_Length(ST_MakeLine(geom::geometry order by ts)::geography) as metres "
                "from location_points where ts >= %(a)s and ts < %(b)s group by source, device) t", window).fetchone()
            visits = conn.execute(
                f"select {VISIT} from visits where start_ts < %(b)s and end_ts > %(a)s order by start_ts",
                window).fetchall()
            messages = conn.execute(
                "select ts, channel, direction, address, contact, left(body, 10000) as body from messages "
                "where ts >= %(a)s and ts < %(b)s order by ts limit 2000", window).fetchall()
            calls = conn.execute(
                "select ts, direction, address, contact, duration_s from calls "
                "where ts >= %(a)s and ts < %(b)s order by ts limit 500", window).fetchall()
            activity = conn.execute(
                "select ts, account, product, title, url from activity where ts >= %(a)s and ts < %(b)s and source <> 'spotify' "
                "order by ts limit 3000", window).fetchall()
            events = conn.execute(
                "select distinct on (start_ts, summary) start_ts, end_ts, all_day, account, calendar, summary, location, "
                "false as recurring from calendar_events "
                "where rrule is null and start_ts < %(b)s and (start_ts >= %(a)s or end_ts > %(a)s) order by start_ts, summary limit 200", window).fetchall()
            weather = conn.execute("select code, high_f, low_f, rain_in, sun_h from weather_days where day = %s", (d,)).fetchone()
            screen = activitywatch.summary(activitywatch.rows(conn, start, end))
            handset = phone.day(conn, start, end)
            repeating = conn.execute(
                "select distinct on (start_ts, summary) start_ts, end_ts, all_day, account, calendar, summary, location, rrule "
                "from calendar_events where rrule is not null and start_ts < %(b)s order by start_ts, summary limit 2000", window).fetchall()
            # a changed single occurrence is stored as its own event: show that one, not the pattern's
            have = {(e["start_ts"], e["summary"]) for e in events}
            events = sorted(events + [e for e in recur.on(repeating, d, start.tzinfo) if (e["start_ts"], e["summary"]) not in have],
                            key=lambda e: (e["start_ts"], e["summary"] or ""))
            gmail = conn.execute(
                "select ts as timestamp_utc, message_id, case when source = 'outlook' and account = '' then 'outlook' else account end as account, "
                "direction, from_addr, from_name, subject from emails "
                "where ts >= %(a)s and ts < %(b)s and not is_spam and not is_trash "
                "order by (direction = 'sent') desc, ts limit 1000",
                window).fetchall()
            metrics = conn.execute(
                "select source, account, metric, value from daily_metrics where date = %s order by metric, account", (d,)).fetchall()
            # a sleep session belongs to the day it ends on; everything else to the day it starts
            health = conn.execute(
                # a sample can summarise a stretch of readings, with its own low and high
                "select type, unit, count(*) as samples, "
                "min(coalesce(case when jsonb_typeof(data->'min') = 'number' then (data->>'min')::float8 end, value)) as min, "
                "avg(value) as avg, "
                "max(coalesce(case when jsonb_typeof(data->'max') = 'number' then (data->>'max')::float8 end, value)) as max "
                "from health_samples where type <> 'sleep' and start_ts >= %(a)s and start_ts < %(b)s "
                "group by type, unit order by type", window).fetchall()
            todo = tasks.day_tasks(conn, d, start.tzinfo)
            watched = personal.watched(conn, {"a": start, "b": end})
            chats = personal.chats(conn, {"a": start, "b": end})
            music = personal.music(conn, {"a": start, "b": end})
            sleep = conn.execute(
                "select start_ts, end_ts, device from health_samples where type = 'sleep' "
                "and end_ts >= %(a)s and end_ts < %(b)s order by start_ts limit 50", window).fetchall()
        photos = zoned(gold(
            "select asset_id, media_type, timestamp_utc, latitude, longitude, city, state from silver_photos "
            "where local_date = ? and coalesce(visibility,'timeline') <> 'hidden' order by timestamp_utc limit 500", [d]))
        # the whole ledger: a purchase of this day may have been refunded later
        ledger = gold(money.LEDGER + " order by timestamp_utc, txn_key", [])
        tx, bank_through = None, None
        if ledger is not None:
            with pg() as conn:
                rules = {r["payee"]: (r["category"], r["source"]) for r in conn.execute("select payee, category, source from spend_rules")}
            tx = [{k: t[k] for k in ("timestamp_utc", "amount", "payee", "description", "institution", "is_transfer", "refunded", "spending")}
                  for t in money.marked(ledger, rules) if t["local_date"] == d]
            pulled = gold("select max(last_snapshot_utc) as at from silver_accounts", [])
            through = money.covered_through(pulled[0]["at"] if pulled else None, start.tzinfo)
            bank_through = through.isoformat() if through else None
        mail = zoned(gold(
            "select timestamp_utc, message_id, direction, from_addr, from_name, subject, to_addrs, cc_addrs from silver_emails "
            "where local_date = ? and not is_spam and not is_trash order by timestamp_utc limit 500", [d]))
        if mail is not None or gmail:
            # the same message can be in Proton (forwarded or imported) and in Gmail
            # ...or in two Google accounts: one line per message, preferring the sending side
            seen = {m["message_id"] for m in mail or []}
            for m in gmail:
                if m["message_id"] not in seen:
                    seen.add(m["message_id"])
                    mail = (mail or []) + [m]
            mail = sorted(mail or [],
                          key=lambda m: m["timestamp_utc"].timestamp() if m["timestamp_utc"].tzinfo
                          else m["timestamp_utc"].replace(tzinfo=dt.timezone.utc).timestamp())
            with pg() as conn:
                accounts = [r["account"] for r in conn.execute(
                    "select distinct account from emails where source = 'gmail' and account <> '' order by 1").fetchall()]
            mail = mailbox.label(mail, accounts)
        return {"date": date, "phone": handset, "screen": screen, "weather": weather, "tasks": todo, "watched": watched, "music": music, "chats": chats, "activity": activity, "events": events, "metrics": metrics, "health": health, "sleep": sleep, "location": loc, "visits": visits, "messages": messages, "calls": calls,
                "photos": photos, "transactions": tx, "bank_through": bank_through, "emails": mail, "thumbnails": bool(IMMICH_API_KEY)}

    # ----- timeline, zoomed out: counts instead of the things themselves -----
    @app.get("/api/timeline/density")
    def timeline_density(start: str, end: str, tz: str | None = None):
        a, _, first, last = _range(start, end, tz)
        if (last - first).days >= density.MOST_DAYS:
            raise HTTPException(400, f"at most {density.MOST_DAYS} days")
        with pg() as conn:
            return density.build(conn, gold, first, last, a.tzinfo)

    # ----- one email's text (not in the day listing: bodies are large) -----
    @app.get("/api/email")
    def email_body(id: str):
        if not 0 < len(id) <= 900:
            raise HTTPException(400, "bad message id")
        with pg() as conn:
            row = conn.execute("select left(body, 100000) as body from emails where message_id = %s "
                               "order by body is null limit 1", (id,)).fetchone()
        if row:
            return {"body": row["body"]}
        # Proton mail text stays in the parsed layer on the encrypted dataset
        try:
            con = duckdb.connect()
            try:
                found = con.execute("select body_text from read_parquet(?, union_by_name=true) "
                                    "where message_id = ? limit 1", [MAIL_PARTS, id]).fetchone()
            finally:
                con.close()
        except duckdb.Error:
            raise HTTPException(503, "mail text is unavailable right now")
        if not found:
            raise HTTPException(404, "message not found")
        return {"body": found[0]}

    # ----- map -----
    def last_report(conn):
        """Changes whenever any device posts, including late uploads of older points."""
        return conn.execute("select max(last_seen) as at from devices").fetchone()["at"]

    # polled by an open map, so that the layers are only fetched again when something arrived
    @app.get("/api/map/stamp")
    def map_stamp():
        with pg() as conn:
            return {"stamp": last_report(conn)}

    @app.get("/api/map")
    def map_layers(start: str, end: str, tz: str | None = None):
        a, b, d1, d2 = _range(start, end, tz)
        with pg() as conn:
            # read before the points: anything arriving meanwhile shows as a newer stamp
            stamp = last_report(conn)
            # thin long ranges evenly instead of cutting them off
            rows = conn.execute(
                "with p as (select ts, source, device, geom::geometry as g, row_number() over (order by ts) as n, "
                "count(*) over () as total from location_points where ts >= %(a)s and ts < %(b)s) "
                "select ts, source, device, ST_Y(g) as lat, ST_X(g) as lon from p "
                "where n %% greatest(1, ceil(total / 30000.0)::int) = 0 order by source, device, ts",
                {"a": a, "b": b}).fetchall()
            visits = conn.execute(
                f"select {VISIT} from visits where start_ts >= %(a)s and start_ts < %(b)s "
                "and geom is not null limit 5000", {"a": a, "b": b}).fetchall()
            latest = conn.execute(
                "select ts, device, battery_pct, ST_Y(geom::geometry) as lat, ST_X(geom::geometry) as lon "
                "from location_points where source='owntracks' order by ts desc limit 1").fetchone()
        photos = gold(
            "select asset_id, local_date, latitude, longitude from silver_photos where local_date between ? and ? "
            "and latitude is not null and coalesce(visibility,'timeline') <> 'hidden' "
            "order by timestamp_utc limit 20000", [d1, d2])
        return {"stamp": stamp, "points": rows, "visits": visits, "latest": latest, "photos": photos, "thumbnails": bool(IMMICH_API_KEY)}

    @app.get("/api/map/places")
    def map_places():
        """Every place ever visited, named or not, for reviewing on the map. Places worked out from the
        track are grouped by their id, imported visits by position (about 100 m)."""
        with pg() as conn:
            rows = conn.execute(
                "with v as (select source, place_id, start_ts, end_ts, geom, "
                "case when source = 'derived' then label else coalesce((select n.name from place_names n "
                "where ST_DWithin(n.geom, visits.geom, 200) order by ST_Distance(n.geom, visits.geom) limit 1), label) end as label "
                "from visits where geom is not null) "
                "select max(case when source = 'derived' then place_id end) as place, max(label) as label, "
                "count(*) as visits, round((sum(extract(epoch from end_ts - start_ts)) / 3600)::numeric, 1)::float8 as hours, "
                "max(end_ts) as last, avg(ST_Y(geom::geometry)) as lat, avg(ST_X(geom::geometry)) as lon "
                "from v group by case when source = 'derived' and place_id is not null then 'p:' || place_id "
                "else 'c:' || round(ST_Y(geom::geometry)::numeric, 3) || ',' || round(ST_X(geom::geometry)::numeric, 3) end "
                "order by 3 desc limit 5000").fetchall()
        return {"places": rows}

    # ----- Immich thumbnails (read-only key, never exposed to the browser) -----
    @app.get("/api/photos/{asset_id}/thumb")
    async def thumb(asset_id: uuid.UUID, size: str = "thumbnail"):
        if size not in ("thumbnail", "preview"):
            raise HTTPException(400, "unknown size")
        if not (IMMICH_URL and IMMICH_API_KEY):
            raise HTTPException(404, "no Immich API key configured")
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.get(f"{IMMICH_URL}/api/assets/{asset_id}/thumbnail",
                                 params={"size": size}, headers={"x-api-key": IMMICH_API_KEY})
        if r.status_code != 200:
            raise HTTPException(404, "thumbnail unavailable")
        return Response(r.content, media_type=r.headers.get("content-type", "image/webp"),
                        headers={"Cache-Control": "private, max-age=86400"})
