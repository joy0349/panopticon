#!/usr/bin/env python3
"""The user's own Jellyfin watch history. Read only.

Every request names the one user id from Infisical (JELLYFIN_USER_ID); no list of users and no
server-wide activity log is ever asked for, so nothing about anybody else is read. Jellyfin keeps
only the latest play date per title: earlier plays of the same title are not known, and later ones
are recorded here as they happen."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys

import pull

BASE = os.environ.get("JELLYFIN_URL", "http://127.0.0.1:8096")
PAGE = 200
OVERLAP = dt.timedelta(days=7)
SAME_SITTING = dt.timedelta(hours=6)  # one viewing moves the play date while it is paused and resumed
USER_RE = re.compile(r"^[0-9a-fA-F]{32}$|^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$")


def when(value: str | None) -> dt.datetime | None:
    """"2026-01-02T03:04:05.1234567Z" (seven decimals)."""
    if not value:
        return None
    try:
        got = dt.datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return got if got.tzinfo else got.replace(tzinfo=dt.timezone.utc)


def row(item: dict) -> dict | None:
    data = item.get("UserData") or {}
    played_at = when(data.get("LastPlayedDate"))
    if not played_at or not item.get("Id"):
        return None  # marked as watched by hand: there is no moment to record
    runtime = int((item.get("RunTimeTicks") or 0) / 10_000_000)
    position = int((data.get("PlaybackPositionTicks") or 0) / 10_000_000)
    finished = bool(data.get("Played")) and position == 0
    watched = runtime if finished else min(position, runtime or position)
    return {"item_id": item["Id"], "played_at": played_at, "kind": (item.get("Type") or "").lower(),
            "title": (item.get("Name") or "")[:500], "series": (item.get("SeriesName") or None),
            "season": item.get("ParentIndexNumber"), "episode": item.get("IndexNumber"),
            "runtime_s": runtime or None, "watched_s": watched, "finished": finished}


def fetch(get, user: str, since: dt.datetime | None) -> list[dict]:
    out: dict = {}
    for wanted in ("IsPlayed", "IsResumable"):
        start = 0
        while True:
            got = get("/Items", userId=user, recursive="true", includeItemTypes="Movie,Episode", filters=wanted,
                      sortBy="DatePlayed", sortOrder="Descending", enableUserData="true", startIndex=start, limit=PAGE)
            if not isinstance(got, dict) or not isinstance(got.get("Items"), list):
                raise pull.Refused("Jellyfin gave an unexpected answer")
            rows = [r for r in map(row, got["Items"]) if r]
            for r in rows:
                if not since or r["played_at"] >= since:
                    out[r["item_id"]] = r
            start += PAGE
            if len(got["Items"]) < PAGE or (since and rows and rows[-1]["played_at"] < since):
                break
    return list(out.values())


UPSERT = (
    "insert into watched (item_id, played_at, kind, title, series, season, episode, runtime_s, watched_s, finished) "
    "values (%(item_id)s, %(played_at)s, %(kind)s, %(title)s, %(series)s, %(season)s, %(episode)s, %(runtime_s)s, "
    "%(watched_s)s, %(finished)s) on conflict (item_id, played_at) do update set kind=excluded.kind, title=excluded.title, "
    "series=excluded.series, season=excluded.season, episode=excluded.episode, runtime_s=excluded.runtime_s, "
    "watched_s=excluded.watched_s, finished=excluded.finished, seen_at=now()")


def store(conn, rows: list[dict]) -> int:
    with conn.transaction():
        for r in rows:
            conn.execute("delete from watched where item_id = %(item_id)s and played_at < %(played_at)s "
                         "and played_at > %(from)s", {**r, "from": r["played_at"] - SAME_SITTING})
            conn.execute(UPSERT, r)
    return len(rows)


def main() -> int:
    import psycopg

    with psycopg.connect(pull.PG_DSN, autocommit=True) as conn:
        key, user = pull.secret("JELLYFIN_API_KEY", "JELLYFIN_TOKEN"), pull.secret("JELLYFIN_USER_ID")
        if not key or not user:
            pull.note(conn, "jellyfin", False, "waiting for JELLYFIN_API_KEY and JELLYFIN_USER_ID in Infisical "
                      "(secrets store, folder /jellyfin)")
            print("no key yet")
            return 0
        got = conn.execute("select good from sync_state where name = 'jellyfin'").fetchone()
        try:
            if not USER_RE.match(user):
                raise pull.Refused("JELLYFIN_USER_ID is not a user id (32 hexadecimal characters)")
            get = pull.client("Jellyfin", BASE, f'MediaBrowser Token="{key}"')
            count = store(conn, fetch(get, user, got[0] - OVERLAP if got and got[0] else None))
        except pull.Refused as exc:
            pull.note(conn, "jellyfin", False, str(exc))
            print(exc)
            return 1
        pull.note(conn, "jellyfin", True, f"{count} recently played titles read")
    print(json.dumps({"titles": count}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
