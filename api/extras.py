"""Small things about the portal itself: the access log and how long ago each
manual export was last uploaded."""
import datetime as dt
import time

from fastapi import FastAPI

# label, upload kinds (router/router.py), months after which a fresh export is due
EXPORTS = (
    ("Google Takeout", ("google-takeout",), 3),
    ("Google Maps Timeline", ("google-timeline",), 6),
    ("Instagram", ("meta-instagram",), 3),
    ("Facebook", ("meta-facebook",), 6),
    ("Samsung Health (Download personal data)", ("samsung-health",), 3),
    ("Spotify", ("spotify",), 12),
    ("Discord", ("discord",), 12),
    ("Hinge", ("hinge",), 12),
    ("LinkedIn", ("linkedin",), 6),
    ("Amazon orders", ("amazon",), 12),
    ("Telegram", ("telegram",), 12),
    ("Contacts (vCard)", ("contacts",), 6),
    ("Outlook mail (.pst)", ("outlook-pst",), 12),
)

QUIET = ("/api/auth/verify", "/api/me", "/api/ingest/", "/api/access")
_recent: dict = {}


def loggable(method: str, path: str) -> bool:
    """What a person did. Left out: the checks behind every static file, device uploads, thumbnails
    (a page of photos is one view, already logged) and upload chunks."""
    if path.startswith(QUIET) or "/thumb" in path:
        return False
    if path.startswith("/api/uploads/") and method in ("PATCH", "HEAD", "OPTIONS"):
        return False
    if method == "GET" and path.startswith("/api/ask/"):
        return False  # polling for the answer to a question that was logged when asked
    return method in ("GET", "POST", "PUT", "PATCH", "DELETE")


def repeated(key: tuple, now: float, window: float = 30) -> bool:
    """A page that refreshes itself is one view, not one per request."""
    if len(_recent) > 500:
        _recent.clear()
    last, _recent[key] = _recent.get(key), now
    return last is not None and now - last < window


def record(pg_dsn: str, who: str, method: str, path: str, query: str, status: int, remote: str) -> None:
    import psycopg

    if not loggable(method, path):
        return
    full = (path + ("?" + query if query else ""))[:500]
    if method == "GET" and repeated((who, full, status), time.monotonic()):
        return
    try:
        with psycopg.connect(pg_dsn, connect_timeout=3) as conn:
            conn.execute("insert into access_log (who, method, path, status, remote) values (%s, %s, %s, %s, %s)",
                         (who[:100], method, full, status, remote[:100]))
    except psycopg.Error as exc:  # reading must not fail because logging did, but say so
        print(f"access log write failed: {type(exc).__name__}")


def due(rows: dict, now: dt.datetime) -> list[dict]:
    """`rows`: {kind: newest upload}."""
    out = []
    for label, kinds, months in EXPORTS:
        last = max((rows[k] for k in kinds if rows.get(k)), default=None)
        days = (now - last).days if last else None
        out.append({"label": label, "last": last, "days": days, "every_months": months,
                    "overdue": days is not None and days > months * 30})
    return out


# (kind of source, query returning name, detail, records, newest) over the person's own devices and accounts
OWN = (
    ("location from", "select device as name, source as detail, count(*) as records, max(ts) as last from location_points "
     "where device <> '' group by 1, 2"),
    ("health data from", "select coalesce(device, source) as name, source as detail, count(*) as records, max(start_ts) as last "
     "from health_samples group by 1, 2"),
    ("exports of", "select account as name, kind as detail, count(*) as records, max(received_at) as last from manifest "
     "where account is not null and account <> '' and status = 'imported' group by 1, 2"),
    ("screen time from", "select device as name, 'ActivityWatch or phone' as detail, count(*) as records, max(start_ts) as last "
     "from screen_events group by 1"),
    ("synced service", "select name, case when ok then 'working' else 'last run failed' end as detail, null::bigint as records, "
     "good as last from sync_state"),
    ("app token", "select name, kind as detail, null::bigint as records, last_seen as last from devices"),
)


def register(app: FastAPI, pg_dsn: str) -> None:
    import psycopg
    from psycopg.rows import dict_row

    def pg():
        return psycopg.connect(pg_dsn, row_factory=dict_row)

    @app.get("/api/access")
    def access(before: int | None = None):
        with pg() as conn:
            rows = conn.execute(
                "select id, ts, who, method, path, status, remote from access_log "
                "where %(b)s::bigint is null or id < %(b)s order by id desc limit 200", {"b": before}).fetchall()
            total = conn.execute("select count(*) as n, min(ts) as since from access_log").fetchone()
        return {"rows": rows, **total}

    @app.get("/api/own")
    def own():
        """Everything of the person's own that feeds in. Only their devices and accounts are listed."""
        with pg() as conn:
            return [{"what": what, **r} for what, sql in OWN for r in conn.execute(sql + " order by last desc nulls last").fetchall()]

    @app.get("/api/exports")
    def exports():
        with pg() as conn:
            rows = {r["kind"]: r["last"] for r in conn.execute(
                "select kind, max(received_at) as last from manifest where status not in ('error', 'duplicate') group by kind")}
        return due(rows, dt.datetime.now(dt.timezone.utc))
