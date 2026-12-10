"""One list of every source that feeds the platform: whether it has data, whether it arrives by
itself, and when something last arrived. Each source is checked on its own, so one that cannot
be read shows as unknown instead of hiding the rest."""
import datetime as dt

from fastapi import FastAPI

import extras

LIVE, SYNC, MANUAL = "Sent by your devices", "Fetched on a schedule", "Exports you upload"

# id, name, group, how it arrives, database, query returning (records, newest), sync_state name or None.
# Queries read the data itself, so a source that runs but stores nothing still shows as empty.
SOURCES = (
    ("location", "Location (OwnTracks)", LIVE, "OwnTracks app, as it moves", "pg",
     "select count(*), max(ts) from location_points where source = 'owntracks'", None),
    ("health", "Health (Panopticon Link)", LIVE, "Panopticon Link app", "pg",
     "select count(*), max(start_ts) from health_samples where manifest_id is null", None),
    ("screen", "Screen time", LIVE, "ActivityWatch and Panopticon Link", "pg",
     "select count(*), max(start_ts) from screen_events", None),
    ("phone", "Phone notifications", LIVE, "Panopticon Link app", "pg",
     "select count(*), max(ts) from phone_events", None),
    ("sms", "Texts and calls", LIVE, "Syncthing sweep from the phone", "pg",
     "select (select count(*) from messages) + (select count(*) from calls), "
     "greatest((select max(ts) from messages), (select max(ts) from calls))", None),
    ("mail", "Mail (Proton)", SYNC, "hourly fetch", "duck",
     "select count(*), max(timestamp_utc) from silver_emails", None),
    ("bank", "Bank accounts (SimpleFIN)", SYNC, "nightly", "duck",
     "select (select count(*) from silver_transactions_base), (select max(last_snapshot_utc) from silver_accounts)", None),
    ("photos", "Photos (Immich)", SYNC, "nightly", "duck",
     "select count(*), max(ingested_at_utc) from silver_photos", None),
    ("tasks", "Tasks (TickTick)", SYNC, "every 15 minutes", "pg",
     "select count(*), max(seen_at) from tasks", "ticktick"),
    ("watched", "Watching (Jellyfin)", SYNC, "hourly", "pg",
     "select count(*), max(played_at) from watched", "jellyfin"),
    ("chats", "AI chats (Open WebUI)", SYNC, "hourly", "pg",
     "select count(*), max(updated_at) from ai_chats where gone_at is null", "openwebui"),
    ("github", "GitHub activity", SYNC, "hourly", "pg",
     "select count(*), max(ts) from github_events", "github"),
    ("spotify", "Listening (Spotify)", SYNC, "every 30 minutes", "pg",
     "select count(*), max(ts) from activity where source = 'spotify'", None),
    ("weather", "Weather (Open-Meteo)", SYNC, "daily", "pg",
     "select count(*), max(fetched) from weather_days", "weather"),
    ("drive", "Instagram exports (Dropbox)", SYNC, "picked up from Dropbox", "pg",
     "select count(*), max(taken_at) from drive_files", None),
    ("maildocs", "Documents attached to mail", SYNC, "every 20 minutes", "pg",
     "select count(*), max(found_at) from mail_documents", None),
    ("tailscale", "Tailnet devices (Tailscale)", SYNC, "every 5 minutes", "pg",
     "select count(*), max(end_ts) from net_presence where source = 'tailscale'", "tailscale"),
    ("gateway", "Home network devices (gateway)", SYNC, "every 5 minutes", "pg",
     "select count(*), max(end_ts) from net_presence where source = 'gateway'", "gateway"),
    ("authentik", "Sign-ins (Authentik)", SYNC, "every 15 minutes", "pg",
     "select count(*), max(ts) from auth_events", "authentik"),
)


def _utc(v):
    """A timestamp the browser can place: DuckDB hands back UTC times without a zone, which it would read
    as its own local time and show unconverted."""
    if isinstance(v, dt.datetime) and v.tzinfo is None:
        return v.replace(tzinfo=dt.timezone.utc)
    return v


def _ago(now: dt.datetime, then):
    if then is None:
        return None
    if then.tzinfo is None:  # DuckDB timestamps without a zone are UTC
        then = then.replace(tzinfo=dt.timezone.utc)
    return max(0, (now - then).days)


def collect(pg_conn, duck_conn, now: dt.datetime) -> list[dict]:
    """`pg_conn` and `duck_conn` may be None when that database is unreachable."""
    sync = {}
    if pg_conn is not None:
        try:
            sync = {r[0]: r[1:] for r in pg_conn.execute("select name, ok, ran, good, detail from sync_state").fetchall()}
        except Exception:
            pg_conn.rollback()
    out = []
    for sid, name, group, how, db, sql, sync_name in SOURCES:
        conn = pg_conn if db == "pg" else duck_conn
        row = {"id": sid, "name": name, "group": group, "automatic": True, "how": how,
               "records": None, "last": None, "ago_days": None, "state": "unknown", "note": None}
        if conn is not None:
            try:
                records, last = conn.execute(sql).fetchone()
                row["records"], row["last"] = int(records or 0), _utc(last)
            except Exception as exc:
                if db == "pg":
                    pg_conn.rollback()
                row["note"] = f"could not be read ({type(exc).__name__})"
        if sync_name and sync_name in sync:
            ok, ran, good, detail = sync[sync_name]
            row["last"] = _utc(good or row["last"])
            if not ok:
                row["state"], row["note"] = "failing", detail
        if row["state"] != "failing" and row["records"] is not None:
            row["state"] = "ok" if row["records"] else "empty"
        row["ago_days"] = _ago(now, row["last"])
        out.append(row)
    return out


def manual(rows: dict, files: dict, now: dt.datetime) -> list[dict]:
    """`rows`: {kind: newest upload}; `files`: {kind: files filed}."""
    out = []
    for item in extras.due(rows, now):
        kinds = next(k for label, k, _ in extras.EXPORTS if label == item["label"])
        n = sum(files.get(k, 0) for k in kinds)
        out.append({"id": kinds[0], "name": item["label"], "group": MANUAL, "automatic": False,
                    "how": f"upload an export, due every {item['every_months']} months", "records": n,
                    "last": _utc(item["last"]), "ago_days": item["days"], "overdue": item["overdue"],
                    "state": "empty" if not n else "due" if item["overdue"] else "ok", "note": None})
    return out


def register(app: FastAPI, pg_dsn: str, gold_db: str) -> None:
    import duckdb
    import psycopg

    @app.get("/api/sources")
    def sources():
        now = dt.datetime.now(dt.timezone.utc)
        try:
            pg = psycopg.connect(pg_dsn, connect_timeout=3)
        except psycopg.Error:
            pg = None
        try:
            duck = duckdb.connect(gold_db, read_only=True)
        except duckdb.Error:
            duck = None  # being rebuilt
        try:
            rows = collect(pg, duck, now)
            kinds, files = {}, {}
            if pg is not None:
                for kind, last, n in pg.execute(
                        "select kind, max(received_at), count(*) from manifest "
                        "where status not in ('error', 'duplicate') group by kind").fetchall():
                    kinds[kind], files[kind] = last, n
            rows += manual(kinds, files, now)
        finally:
            if pg is not None:
                pg.close()
            if duck is not None:
                duck.close()
        return rows
