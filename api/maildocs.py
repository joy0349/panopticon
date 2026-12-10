#!/usr/bin/env python3
"""Sends documents waiting in the mail outbox to Paperless, a few at a time, then notes on each
which message it came from. Runs as `portal`, after importers/mail_documents.py. Prints counts only."""
from __future__ import annotations

import datetime as dt
import os
import pathlib
import sys
import urllib.parse
import zoneinfo

import documents

OUTBOX = pathlib.Path(os.environ.get("MAILDOCS_OUTBOX", "/srv/local/maildocs"))
USER = os.environ.get("PAPERLESS_USER", "admin")
ZONE = os.environ.get("DEFAULT_TZ", "UTC")
AT_ONCE = int(os.environ.get("MAILDOCS_AT_ONCE", "50"))  # in Paperless's queue at any time
TAG = "Email"
GIVE_UP = dt.timedelta(days=2)


def title(name: str) -> str:
    stem = name.rsplit(".", 1)[0] if "." in name else name
    return " ".join(stem.replace("_", " ").split())[:128] or "Email attachment"


def day(row: dict, zone: dt.tzinfo | None = None) -> str:
    return row["sent_at"].astimezone(zone or zoneinfo.ZoneInfo(ZONE)).date().isoformat()


def note(row: dict, zone: dt.tzinfo | None = None) -> str:
    where = row["account"] or ("Proton" if row["source"] == "proton" else "Gmail")
    return (f"From an email attachment ({where}), {day(row, zone)}\n"
            f"Sender: {row['from_addr'] or 'unknown'}\nSubject: {row['subject'] or '(none)'}\nFile: {row['name']}")


def outcome(task: dict | None) -> tuple[str, int | None, str] | None:
    """(status, document id, detail) once Paperless has finished with a file; None while it has not."""
    if not task:
        return None
    state = str(task.get("status") or "").lower()
    result = task.get("result_data") or {}
    if state == "success":
        doc = result.get("document_id") or next(iter(task.get("related_document_ids") or []), None)
        if result.get("duplicate_of"):
            return "duplicate", result["duplicate_of"], ""
        return ("added", doc, "") if doc else ("failed", None, str(result.get("reason") or "no document made")[:300])
    if state in ("failure", "revoked"):
        detail = str(result.get("error_message") or result.get("reason") or "")[:300]
        if result.get("duplicate_of") or "duplicate" in detail.lower():
            return "duplicate", result.get("duplicate_of"), ""
        return "failed", None, detail
    return None


def main() -> int:
    import httpx
    import psycopg
    from psycopg.rows import dict_row

    headers = {"Remote-User": USER, "Accept": documents.ACCEPT, "Host": urllib.parse.urlsplit(documents.PUBLIC_URL).hostname}
    counts: dict = {}
    with psycopg.connect(os.environ.get("PG_DSN", "dbname=panopticon"), autocommit=True, row_factory=dict_row) as conn, \
            httpx.Client(base_url=documents.PAPERLESS + "/api/", headers=headers, timeout=120, trust_env=False) as paper:
        def call(method: str, path: str, **kw):
            r = paper.request(method, path, **kw)
            r.raise_for_status()
            return r.json()

        def finish(row: dict, status: str, doc: int | None, detail: str) -> None:
            if status == "added":
                try:
                    call("POST", f"documents/{doc}/notes/", json={"note": note(row)})
                except httpx.HTTPStatusError as exc:
                    detail = f"added without its note ({exc.response.status_code})"
            conn.execute("update mail_documents set status = %s, doc_id = %s, detail = %s where sha256 = %s",
                         (status, doc, detail, row["sha256"]))
            (OUTBOX / f"{row['sha256']}.{row['ext']}").unlink(missing_ok=True)
            counts[status] = counts.get(status, 0) + 1

        try:
            pending = 0
            for row in conn.execute("select * from mail_documents where status = 'sent'").fetchall():
                found = call("GET", "tasks/", params={"task_id": row["task"]})
                rows = found["results"] if isinstance(found, dict) else found
                done = outcome(next((t for t in rows if t.get("task_id") == row["task"]), None))
                if done:
                    finish(row, *done)
                elif dt.datetime.now(dt.timezone.utc) - row["sent_to_paperless"] > GIVE_UP:
                    finish(row, "failed", None, "Paperless never reported on it")
                else:
                    pending += 1

            waiting = conn.execute("select * from mail_documents where status = 'waiting' order by sent_at desc limit %s",
                                   (max(0, AT_ONCE - pending),)).fetchall()
            tag = None
            if waiting:
                found = call("GET", "tags/", params={"name__iexact": TAG})["results"]
                tag = found[0]["id"] if found else call("POST", "tags/", json={"name": TAG, "matching_algorithm": 0})["id"]
            for row in waiting:
                path = OUTBOX / f"{row['sha256']}.{row['ext']}"
                if not path.is_file():
                    finish(row, "failed", None, "the copy in the outbox is missing")
                    continue
                try:
                    with open(path, "rb") as fh:
                        task = call("POST", "documents/post_document/", files={"document": (documents.safe_filename(row["name"]), fh)},
                                    data={"title": title(row["name"]), "created": documents.date_in_name(row["name"]) or day(row),
                                          "tags": str(tag)})
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code >= 500:
                        raise
                    finish(row, "failed", None, f"refused ({exc.response.status_code}): {exc.response.text[:200]}")
                    continue
                conn.execute("update mail_documents set status = 'sent', task = %s, sent_to_paperless = now() where sha256 = %s",
                             (str(task), row["sha256"]))
                counts["sent"] = counts.get("sent", 0) + 1
        except httpx.HTTPError as exc:
            print(f"the document service did not answer: {type(exc).__name__}")
            return 1
        total = conn.execute("select status, count(*) as n from mail_documents group by 1 order by 1").fetchall()
    every = ", ".join(f"{r['status']} {r['n']}" for r in total) or "none"
    print(f"this run: {counts or 'nothing to do'}; all: {every}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
