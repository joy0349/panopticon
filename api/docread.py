#!/usr/bin/env python3
"""Reads new and changed Paperless documents into doc_fields with the local model, a few per run.
Runs as `portal`, the one service account allowed to call Paperless, and calls it the way the
portal does. Prints counts only."""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import time
import urllib.parse
import urllib.request

import docfields
import documents
import llm
import maildocs

BUDGET_S = int(os.environ.get("DOCREAD_BUDGET_S", "600"))
USER = os.environ.get("PAPERLESS_USER", "admin")


def get(path: str) -> dict:
    request = urllib.request.Request(
        documents.PAPERLESS + "/api/" + path,
        headers={"Remote-User": USER, "Accept": documents.ACCEPT, "Host": urllib.parse.urlsplit(documents.PUBLIC_URL).hostname})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=60) as r:
        return json.load(r)


def patch(path: str, body: dict) -> dict:
    request = urllib.request.Request(
        documents.PAPERLESS + "/api/" + path, data=json.dumps(body).encode(), method="PATCH",
        headers={"Remote-User": USER, "Accept": documents.ACCEPT, "Content-Type": "application/json",
                 "Host": urllib.parse.urlsplit(documents.PUBLIC_URL).hostname})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=60) as r:
        return json.load(r)


def name_date(doc: dict) -> str | None:
    return documents.date_in_name(doc.get("original_file_name")) or documents.date_in_name(doc.get("title"))


def redate(conn, dry: bool = False) -> int:
    """Gives each document whose name carries a date that document date (Paperless keeps the
    upload date apart, as `added`). Once per document, so a date changed by hand afterwards stays.
    The previous date is kept in doc_dates."""
    done = {row[0] for row in conn.execute("select doc_id from doc_dates").fetchall()}
    # the whole list first: changing a date reorders it, and pages read in between would shift
    docs, page = {}, 1
    while True:
        found = get(f"documents/?ordering=id&page={page}&page_size=100&truncate_content=true")
        docs.update((d["id"], d) for d in found["results"])
        if not found.get("next"):
            break
        page += 1
    changed = 0
    for doc, d in docs.items():
        new = name_date(d)
        if doc in done or not new:
            continue
        was = str(d.get("created") or "")[:10]
        if dry:
            if was != new:
                print(f"{doc:6} {was} -> {new}  {d.get('original_file_name')}")
                changed += 1
            continue
        # recorded first: if the change then fails, the row is taken back with it
        with conn.transaction():
            conn.execute("insert into doc_dates (doc_id, was, now) values (%s, %s, %s)", (doc, was or None, new))
            if was != new:
                patch(f"documents/{doc}/", {"created": new})
                changed += 1
    return changed


def set_by_someone(doc: int) -> bool:
    """Whether a person or an upload step has changed the document date since Paperless took it in."""
    found = get(f"documents/{doc}/history/")
    rows = found["results"] if isinstance(found, dict) else found
    return any(h.get("actor") and "created" in (h.get("changes") or {}) for h in rows)


def model_date(conn, doc: int, d: dict, fields: dict | None) -> str | None:
    """For a newly read document with no date in its name, the model's date (a pay stub's pay
    date) replaces the one Paperless picked from the text. Mail attachments keep the mail date,
    and a date changed by hand stays. Returns Paperless's new `modified` stamp if it changed."""
    new = (fields or {}).get("date")
    was = str(d.get("created") or "")[:10]
    if not new or new == was or name_date(d) or new > (dt.date.today() + dt.timedelta(days=366)).isoformat():
        return None
    if conn.execute("select 1 from doc_dates where doc_id = %s", (doc,)).fetchone():
        return None
    mail = get("tags/?name__iexact=" + maildocs.TAG)["results"]
    if any(t["id"] in (d.get("tags") or []) for t in mail) or set_by_someone(doc):
        return None
    with conn.transaction():
        conn.execute("insert into doc_dates (doc_id, was, now, source) values (%s, %s, %s, 'model')", (doc, was or None, new))
        return str(patch(f"documents/{doc}/", {"created": new}).get("modified") or "")


def listing() -> dict:
    """{id: (modified, title)} of every document that is not in the trash."""
    out: dict = {}
    page = 1
    while True:
        found = get(f"documents/?page={page}&page_size=100&truncate_content=true")
        for d in found["results"]:
            out[d["id"]] = (str(d.get("modified") or ""), d.get("title") or "")
        if not found.get("next"):
            return out
        page += 1


def main() -> int:
    import psycopg

    dsn = os.environ.get("PG_DSN", "dbname=panopticon")
    dry = "--dry-dates" in sys.argv
    ok = True
    with psycopg.connect(dsn, autocommit=True) as conn:
        try:
            changed = redate(conn, dry)
            print(f"document dates from names: {changed} {'would change' if dry else 'changed'}")
        except OSError as exc:
            ok = False
            print(f"the document service did not answer: {type(exc).__name__}")
    if dry or not llm.configured():
        if not dry:
            print("no model key: no fields read")
        return 0 if ok else 1
    until = time.monotonic() + BUDGET_S
    counts = {"read": 0, "unusable": 0, "removed": 0, "dated": 0}
    with psycopg.connect(dsn, autocommit=True) as conn:
        try:
            docs = listing()
            counts["removed"] = conn.execute("delete from doc_fields where not doc_id = any(%s::int[])", (list(docs),)).rowcount
            have = dict(conn.execute("select doc_id, modified from doc_fields").fetchall())
            for doc, (modified, title) in sorted(docs.items(), reverse=True):
                if time.monotonic() >= until:
                    break
                if have.get(doc) == modified:
                    continue
                d = get(f"documents/{doc}/")
                text = d.get("content") or ""
                fields = None
                if len(text.strip()) >= 40:
                    reply = llm.chat(docfields.SYSTEM, f"Title: {title}\n\n{docfields.excerpt(text)}", 350, docfields.SCHEMA, 300)
                    fields = docfields.judge(reply, text)
                if doc not in have:  # the first reading only
                    stamp = model_date(conn, doc, d, fields)
                    if stamp is not None:
                        modified = stamp
                        counts["dated"] += 1
                conn.execute(
                    "insert into doc_fields (doc_id, modified, title, fields) values (%s, %s, %s, %s) on conflict (doc_id) do update "
                    "set modified = excluded.modified, title = excluded.title, fields = excluded.fields, read_at = now()",
                    (doc, modified, title[:200], None if fields is None else json.dumps(fields)))
                counts["read" if fields else "unusable"] += 1
        except llm.Unavailable as exc:
            ok = False
            print(exc)
        except OSError as exc:
            ok = False
            print(f"the document service did not answer: {type(exc).__name__}")
    print(json.dumps(counts))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
