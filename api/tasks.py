"""Tasks as read from TickTick by importers/ticktick.py. Read only."""
import datetime as dt
import os
import zoneinfo

TZ = os.environ.get("DEFAULT_TZ", "UTC")
COLUMNS = "id, project, title, content, status, priority, start_at, due_at, completed_at, all_day, tz, repeats is not null as repeats, tags"


def due_day(task: dict, zone: dt.tzinfo) -> dt.date | None:
    """The calendar day a task is due. An all-day date is midnight where it was set, so it is read in
    that zone: seen from further west it would fall on the day before."""
    due = task.get("due_at") or task.get("start_at")
    if not due:
        return None
    if task.get("all_day") and task.get("tz"):
        try:
            return due.astimezone(zoneinfo.ZoneInfo(task["tz"])).date()
        except (zoneinfo.ZoneInfoNotFoundError, ValueError):
            pass
    return due.astimezone(zone).date()


def agenda(rows: list[dict], today: dt.date, zone: dt.tzinfo, ahead: int = 14) -> dict:
    """Open tasks sorted into overdue, today, the coming days, later and undated."""
    out: dict = {"overdue": [], "today": [], "upcoming": [], "later": [], "undated": []}
    for r in rows:
        day = due_day(r, zone)
        r = {**r, "due_day": day.isoformat() if day else None}
        key = "undated" if not day else "overdue" if day < today else "today" if day == today \
            else "upcoming" if day <= today + dt.timedelta(days=ahead) else "later"
        out[key].append(r)
    for key, group in out.items():
        group.sort(key=lambda r: (r["due_day"] or "", -r["priority"], r["title"].casefold()))
    return out


def on_day(rows: list[dict], day: dt.date, zone: dt.tzinfo) -> list[dict]:
    """Of the candidate rows: those completed that day, or still open and due that day."""
    out = []
    for r in rows:
        done = r["completed_at"] and r["completed_at"].astimezone(zone).date() == day
        if done or (r["status"] == 0 and due_day(r, zone) == day):
            out.append({**r, "done": bool(done)})
    return sorted(out, key=lambda r: (not r["done"], r["completed_at"] or r["due_at"] or r["start_at"]))


def day_tasks(conn, day: dt.date, zone: dt.tzinfo) -> list[dict]:
    """`conn` must give rows as dicts. For the timeline."""
    start = dt.datetime.combine(day, dt.time(), zone)
    window = {"a": start - dt.timedelta(days=1), "b": start + dt.timedelta(days=2)}
    rows = conn.execute(
        f"select {COLUMNS} from tasks where gone_at is null and (completed_at >= %(a)s and completed_at < %(b)s "
        "or status = 0 and coalesce(due_at, start_at) >= %(a)s and coalesce(due_at, start_at) < %(b)s) limit 500", window).fetchall()
    return on_day(rows, day, zone)


def register(app, pg_dsn: str) -> None:
    import psycopg
    from psycopg.rows import dict_row

    @app.get("/api/tasks")
    def tasks():
        zone = zoneinfo.ZoneInfo(TZ)
        today = dt.datetime.now(zone).date()
        with psycopg.connect(pg_dsn, row_factory=dict_row) as conn:
            sync = conn.execute("select ran, ok, detail, good from sync_state where name = 'ticktick'").fetchone()
            still_open = conn.execute(f"select {COLUMNS} from tasks where status = 0 and gone_at is null limit 3000").fetchall()
            done = conn.execute(f"select {COLUMNS} from tasks where status = 2 and gone_at is null "
                                "order by completed_at desc nulls last limit 50").fetchall()
            total = conn.execute("select count(*) as n from tasks where status = 2 and gone_at is null").fetchone()["n"]
        return {"sync": sync, "open": agenda(still_open, today, zone), "completed": done, "completed_total": total}
