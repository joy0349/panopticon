"""Health data pushed by the Panopticon phone app (Samsung Health Data SDK).

Authentication is the same per-device token as OwnTracks (Basic auth). The app may resend
anything: samples are keyed by Samsung's record id, so a repeat updates in place.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging

import psycopg
from fastapi import FastAPI, HTTPException, Request, Response
from psycopg.types.json import Jsonb

import parsers

MAX_BODY = 8 * 1024 * 1024
TOKEN_CHARS = 32  # secrets.token_urlsafe(24), see location.py
log = logging.getLogger("uvicorn.error")

SAMPLE_SQL = (
    "insert into health_samples (source, type, uid, start_ts, end_ts, value, unit, device, data) values "
    "('samsung-health', %(type)s, %(uid)s, %(start_ts)s, %(end_ts)s, %(value)s, %(unit)s, %(device)s, %(data)s) "
    "on conflict (source, type, uid) do update set start_ts = excluded.start_ts, end_ts = excluded.end_ts, "
    "value = excluded.value, unit = excluded.unit, device = excluded.device, data = excluded.data"
)
DAILY_SQL = (
    "insert into daily_metrics (date, source, account, metric, value) values "
    "(%(date)s, 'samsung-health', '', %(metric)s, %(value)s) "
    "on conflict (source, account, metric, date) do update set value = excluded.value"
)


def register(app: FastAPI, pg_dsn: str) -> None:
    @app.post("/api/ingest/health")
    async def ingest_health(request: Request):
        deny = Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="panopticon"'})
        scheme, _, value = request.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "basic":
            return deny
        try:
            name, _, token = base64.b64decode(value).decode().partition(":")
        except Exception:
            return deny
        with psycopg.connect(pg_dsn) as conn:  # one transaction per batch
            dev = conn.execute("select id from devices where token_sha256=%s and (scopes is null or 'health' = any(scopes))",
                               (hashlib.sha256(token.encode()).digest(),)).fetchone()
            if not dev:
                # enough to tell a mistyped token from a wrong one; never the token itself
                known = conn.execute("select 1 from devices where name=%s", (name[:40],)).fetchone()
                log.warning("health ingest refused: device %s, token of %d characters (expected %d)",
                            "known" if known else "unknown", len(token), TOKEN_CHARS)
                return deny
            raw = bytearray()
            async for chunk in request.stream():
                raw += chunk
                if len(raw) > MAX_BODY:
                    raise HTTPException(413, "batch too large")
            try:
                samples, deleted, daily = parsers.health_batch(json.loads(bytes(raw)))
            except ValueError as exc:
                raise HTTPException(400, str(exc)[:300])
            with conn.cursor() as cur:
                if samples:
                    cur.executemany(SAMPLE_SQL, [{**s, "data": Jsonb(s["data"])} for s in samples])
                if deleted:
                    cur.executemany("delete from health_samples where source='samsung-health' "
                                    "and type=%(type)s and uid=%(uid)s", deleted)
                if daily:
                    cur.executemany(DAILY_SQL, daily)
            conn.execute("update devices set last_seen=now() where id=%s", (dev[0],))
        return {"samples": len(samples), "deleted": len(deleted), "daily": len(daily)}
