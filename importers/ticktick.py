#!/usr/bin/env python3
"""TickTick (tasks, and through their dates the calendar) into Panopticon. Read only.

Started by deploy/panopticon-ticktick, which fetches the API token from Infisical and puts it
in this process's environment; it is never written anywhere. TickTick's Open API
(developer.ticktick.com/docs) gives the open tasks per list and the completed ones per time range,
at most 200 at a time, so busy ranges are halved until they fit."""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

PG_DSN = os.environ.get("PG_DSN", "dbname=panopticon")
BASE = "https://api.ticktick.com/open/v1"
TOKEN_NAMES = ("TICKTICK_API_TOKEN", "TICKTICK_API_KEY", "TICKTICK_TOKEN", "TICKTICK_ACCESS_TOKEN")
FIRST_DAY = dt.datetime(2013, 1, 1, tzinfo=dt.timezone.utc)  # TickTick's first year
OVERLAP = dt.timedelta(days=21)  # completions are re-read this far back: late phone syncs, edits
PAGE = 200


class Refused(Exception):
    """Safe to show: carries no task text and no token."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def token(env=os.environ) -> str | None:
    return next((env[n].strip() for n in TOKEN_NAMES if env.get(n, "").strip()), None)


def client(key: str):
    opener = urllib.request.build_opener(_NoRedirect)

    def call(method: str, path: str, body: dict | None = None):
        request = urllib.request.Request(
            BASE + path, method=method, data=None if body is None else json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": "panopticon"})
        for attempt in range(4):
            try:
                with opener.open(request, timeout=40) as r:
                    return json.loads(r.read() or b"null")
            except urllib.error.HTTPError as exc:
                if exc.code in (429, 500, 502, 503) and attempt < 3:
                    time.sleep(15 * (attempt + 1))
                    continue
                if exc.code == 401:
                    raise Refused("TickTick refused the token (401): it may be revoked or expired") from None
                if exc.code == 404:
                    return None
                raise Refused(f"TickTick answered {exc.code} to {path.split('/')[1]}") from None
            except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError):
                if attempt == 3:
                    raise Refused("TickTick could not be reached") from None
                time.sleep(5 * (attempt + 1))

    return call


def when(value: str | None) -> dt.datetime | None:
    """"2019-11-13T03:00:00+0000", with or without milliseconds."""
    if not value:
        return None
    try:
        got = dt.datetime.fromisoformat(value)
    except ValueError:
        return None
    return got if got.tzinfo else got.replace(tzinfo=dt.timezone.utc)


def stamp(value: dt.datetime) -> str:
    return value.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000+0000")


def row(task: dict, lists: dict) -> dict:
    items = [i.get("title") for i in task.get("items") or [] if i.get("title")]
    text = "\n".join(filter(None, (task.get("content"), task.get("desc"), *(f"- {i}" for i in items))))
    project = task.get("projectId") or ""
    status = int(task.get("status") or 0)
    return {
        "id": task["id"], "project_id": project,
        "project": lists.get(project) or ("Inbox" if project.startswith("inbox") else None),
        "title": (task.get("title") or "")[:1000], "content": text[:20000] or None, "status": status,
        "priority": int(task.get("priority") or 0), "start_at": when(task.get("startDate")),
        "due_at": when(task.get("dueDate")),
        "completed_at": when(task.get("completedTime")) if status == 2 else None,
        "all_day": bool(task.get("isAllDay")), "tz": task.get("timeZone") or None,
        "repeats": task.get("repeatFlag") or None, "tags": [str(t) for t in task.get("tags") or []],
    }


def completed(call, start: dt.datetime, end: dt.datetime):
    """Every task completed in [start, end]."""
    got = call("POST", "/task/completed", {"startDate": stamp(start), "endDate": stamp(end)}) or []
    if len(got) < PAGE or end - start <= dt.timedelta(minutes=10):
        yield from got
        return
    middle = start + (end - start) / 2
    yield from completed(call, start, middle)
    yield from completed(call, middle, end)


def fetch(call, since: dt.datetime, now: dt.datetime) -> tuple[dict, dict, dict]:
    """(lists, open tasks, completed tasks), each by id."""
    projects = call("GET", "/project")
    if projects is None:
        raise Refused("TickTick returned no list of projects")
    lists = {p["id"]: p.get("name") or "" for p in projects}
    still_open: dict = {}
    for project in [*lists, "inbox"]:  # the inbox is not in the project list
        data = call("GET", f"/project/{urllib.parse.quote(project, safe='')}/data")
        for task in (data or {}).get("tasks") or []:
            still_open[task["id"]] = task
    done: dict = {}
    start = since
    while start < now:  # a year at a time keeps the first run's halving shallow
        end = min(start + dt.timedelta(days=366), now + dt.timedelta(days=1))
        for task in completed(call, start, end):
            done[task["id"]] = {**task, "status": 2}
        start = end
    return lists, still_open, done


UPSERT = (
    "insert into tasks (id, project_id, project, title, content, status, priority, start_at, due_at, completed_at, "
    "all_day, tz, repeats, tags) values (%(id)s, %(project_id)s, %(project)s, %(title)s, %(content)s, %(status)s, "
    "%(priority)s, %(start_at)s, %(due_at)s, %(completed_at)s, %(all_day)s, %(tz)s, %(repeats)s, %(tags)s) "
    "on conflict (id) do update set project_id=excluded.project_id, project=coalesce(excluded.project, tasks.project), "
    "title=excluded.title, content=excluded.content, status=excluded.status, priority=excluded.priority, "
    "start_at=excluded.start_at, due_at=excluded.due_at, completed_at=excluded.completed_at, all_day=excluded.all_day, "
    "tz=excluded.tz, repeats=excluded.repeats, tags=excluded.tags, seen_at=now(), gone_at=null")


def store(conn, lists: dict, still_open: dict, done: dict) -> dict:
    """Writes one complete reading. An open task that is no longer returned, and was not
    completed, was deleted or abandoned in TickTick: it is marked, not removed."""
    rows = [row(t, lists) for t in {**still_open, **done}.values()]
    with conn.transaction():
        with conn.cursor() as cur:
            cur.executemany(UPSERT, rows)
        gone = conn.execute("update tasks set gone_at = now() where status = 0 and gone_at is null and not id = any(%s)",
                            ([r["id"] for r in rows],)).rowcount
    return {"lists": len(lists), "open": len(still_open), "completed": len(done), "gone": gone}


def note(conn, ok: bool, detail: str, full: bool = False) -> None:
    conn.execute(
        "insert into sync_state (name, ran, ok, detail, good) values ('ticktick', now(), %(ok)s, %(d)s, case when %(ok)s then now() end) "
        "on conflict (name) do update set ran = now(), ok = %(ok)s, detail = %(d)s, good = case when %(ok)s then now() else sync_state.good end",
        {"ok": ok, "d": detail[:500]})


def main() -> int:
    import psycopg

    with psycopg.connect(PG_DSN, autocommit=True) as conn:
        key = token()
        if not key:
            note(conn, False, "waiting for TICKTICK_API_TOKEN in Infisical (secrets store, folder /ticktick)")
            print("no token yet")
            return 0
        got = conn.execute("select good from sync_state where name = 'ticktick'").fetchone()
        now = dt.datetime.now(dt.timezone.utc)
        since = got[0] - OVERLAP if got and got[0] else FIRST_DAY
        try:
            counts = store(conn, *fetch(client(key), since, now))
        except Refused as exc:
            note(conn, False, str(exc))
            print(exc)
            return 1
        note(conn, True, f"{counts['open']} open and {counts['completed']} completed tasks read from {counts['lists']} lists")
    print(json.dumps(counts))
    return 0


if __name__ == "__main__":
    sys.exit(main())
