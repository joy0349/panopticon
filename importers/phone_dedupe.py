#!/usr/bin/env python3
"""Marks phone notifications (and media plays) that Panopticon also holds as the real record, run
hourly as `collector` by panopticon-phone.service. Nothing is deleted: `copy_of` says what it repeats
(message | email | call | notification | spotify) and the timeline then shows it once.

A record can arrive long after its notification (an Instagram export, a mail fetch), so unmatched
rows are looked at again for 60 days."""
from __future__ import annotations

import bisect
import datetime as dt
import os
import re
import sys

UTC = dt.timezone.utc
SMS = ("com.samsung.android.messaging", "com.google.android.apps.messaging")
INSTAGRAM = ("com.instagram.android",)
MAIL = ("ch.protonmail.android", "me.proton.android.mail", "com.google.android.gm", "com.samsung.android.email.provider")
DIALER = ("com.samsung.android.dialer", "com.google.android.dialer", "com.samsung.android.incallui", "com.android.server.telecom")
SPOTIFY = ("com.spotify.music",)
LOOK_BACK = dt.timedelta(days=60)
TWICE = dt.timedelta(minutes=10)
MAILBOXES = os.environ.get("MAIL_PARTS", "/srv/personal-data/bronze/proton-mail/parsed/part-*.parquet")


def norm(text) -> str:
    return " ".join(str(text or "").lower().split())


class Records:
    """(time, text) pairs searchable around a moment."""

    def __init__(self, rows):
        self.rows = sorted(((t, norm(x)) for t, x in rows), key=lambda r: r[0])
        self.times = [r[0] for r in self.rows]

    def around(self, ts, before: dt.timedelta, after: dt.timedelta):
        i = bisect.bisect_left(self.times, ts - before)
        while i < len(self.rows) and self.times[i] <= ts + after:
            yield self.rows[i][1]
            i += 1


def says(record: str, shown: str) -> bool:
    """Whether a notification's text shows this record: its start, or the whole of a short one."""
    if not record:
        return False
    if len(record) < 8:
        return shown == record or shown.endswith(": " + record)
    return record[:50] in shown


def match(n: dict, found: dict) -> str | None:
    """n: ts, package, title, body, kind. found: name -> Records."""
    package, text, ts = n["package"], norm(n["body"]), n["ts"]
    shown = norm(f"{n['title']}: {n['body']}")
    minutes = lambda m: dt.timedelta(minutes=m)
    if n["kind"] == "media":
        title = norm(n["title"])
        if package in SPOTIFY and title and any(r == f"listened to {title}" for r in found["spotify"].around(ts, minutes(15), minutes(15))):
            return "spotify"
        return None
    for names, key in ((SMS, "sms"), (INSTAGRAM, "instagram")):
        if package in names:
            near = found[key].around(ts, minutes(5), minutes(5))
            return "message" if any(says(r, text) or says(r, shown) for r in near) else None
    if package in MAIL:
        near = found["mail"].around(ts, dt.timedelta(hours=12), minutes(10))
        return "email" if any(len(subject) >= 6 and subject[:60] in shown for subject in near) else None
    if package in DIALER and any(True for _ in found["calls"].around(ts, minutes(4), minutes(4))):
        return "call"
    return None


def repeats(rows: list[dict]) -> list[int]:
    """ids of notifications saying what another said shortly before (the same mail announced by two
    apps, an app announcing twice). rows: id, ts, title, body, copy_of; any order."""
    last: dict = {}
    out = []
    for r in sorted(rows, key=lambda r: (r["ts"], r["id"])):
        said = norm(r["body"])
        if len(said) < 8:
            continue
        key = (norm(r["title"]), said)
        # two mail apps title the same message differently: the subject line alone identifies it
        key = ("mail", said[:60]) if r["package"] in MAIL else key
        if key in last and r["ts"] - last[key] <= TWICE and r["copy_of"] is None:
            out.append(r["id"])
        last[key] = r["ts"]
    return out


def mail_rows(conn, since):
    rows = conn.execute("select ts, subject from emails where ts >= %s and subject is not null", (since,)).fetchall()
    try:
        import duckdb

        con = duckdb.connect()
        rows += con.execute("select sent_at, subject from read_parquet(?, union_by_name=true) where sent_at >= ? "
                            "and subject is not null", [MAILBOXES, since]).fetchall()
        con.close()
    except Exception as exc:  # Gmail rows still match; the rest are retried next run
        print(f"Proton mail unavailable: {type(exc).__name__}", file=sys.stderr)
    return rows


def main() -> int:
    import psycopg
    from psycopg.rows import dict_row

    since = dt.datetime.now(UTC) - LOOK_BACK
    wide = since - dt.timedelta(days=1)
    with psycopg.connect(os.environ.get("PG_DSN", "dbname=panopticon"), row_factory=dict_row) as conn:
        rows = conn.execute("select id, ts, kind, package, title, body, copy_of from phone_events "
                            "where kind in ('notification', 'media') and ts >= %s", (since,)).fetchall()
        if not rows:
            print("no phone notifications yet")
            return 0
        pairs = lambda sql: [(r["ts"], r["text"]) for r in conn.execute(sql, (wide,)).fetchall()]
        with psycopg.connect(os.environ.get("PG_DSN", "dbname=panopticon")) as plain:
            mail = mail_rows(plain, wide)
        found = {
            "sms": Records(pairs("select ts, body as text from messages where channel in ('sms','mms') and direction <> 'out' and ts >= %s")),
            "instagram": Records(pairs("select ts, body as text from messages where channel = 'instagram' and direction <> 'out' and ts >= %s")),
            "calls": Records(pairs("select ts, '' as text from calls where ts >= %s")),
            "spotify": Records(pairs("select ts, title as text from activity where source = 'spotify' and ts >= %s")),
            "mail": Records(mail),
        }
        marks = {}
        for r in rows:
            if r["copy_of"] is None and (what := match(r, found)):
                marks[r["id"]] = r["copy_of"] = what
        for i in repeats([r for r in rows if r["kind"] == "notification"]):
            marks[i] = "notification"
        if marks:
            with conn.cursor() as cur:
                cur.executemany("update phone_events set copy_of=%s where id=%s", [(w, i) for i, w in marks.items()])
    counts: dict = {}
    for what in marks.values():
        counts[what] = counts.get(what, 0) + 1
    print(f"looked at {len(rows)} phone events; newly matched: {counts or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
