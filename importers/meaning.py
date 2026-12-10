#!/usr/bin/env python3
"""Search by meaning. Each day of a conversation, each email, event, task and AI chat message is
turned into numbers by the local embedding model (llm.py checks where the text goes) and only those
numbers are kept, with a pointer back. A question is compared with them and the closest records are
read again from where they live, so what is deleted, spam or trash there is never shown from here.

Run on a timer, it indexes what is new or changed, newest first, for a limited time."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import sys
import time
import zoneinfo

import llm

TZ = os.environ.get("DEFAULT_TZ", "UTC")
GOLD_DB = os.environ.get("GOLD_DB", "/srv/local/gold/panopticon.duckdb")
MAIL_PARTS = os.environ.get("MAIL_PARTS", "/srv/personal-data/bronze/proton-mail/parsed/part-*.parquet")
BUDGET_S = int(os.environ.get("MEANING_BUDGET_S", "2100"))
BATCH = 8        # small, so that a question asked meanwhile does not wait long
CHUNK = 800      # characters of a conversation in one piece
MOST = 6         # pieces of one conversation day
MAIL = 900       # characters of an email's body: what it is about is at the top
WHOLE = 1500     # no piece is longer: the model takes about 2,000 tokens at once
FLOOR = 0.45     # cosine similarity below which a record is not about the question
SOURCES = {"messages": ("message",), "email": ("email", "proton"), "calendar": ("calendar",),
           "tasks": ("task",), "chats": ("chat",)}
THREAD = "coalesce(nullif(address, ''), contact, '')"


def tidy(text: str | None) -> str:
    """One line, without links and markup, which say little and fill the piece."""
    return " ".join(re.sub(r"https?://\S+|<[^>]{0,400}>", " ", text or "").split())


def chunks(header: str, lines: list[str], size: int = CHUNK, most: int = MOST) -> list[str]:
    out: list[str] = []
    current = ""
    for text in lines:
        text = text[:size]
        if not text:
            continue
        if current and len(current) + len(text) + 1 > size:
            out.append(current)
            current = ""
        current = f"{current}\n{text}" if current else text
    if current:
        out.append(current)
    return [f"{header[:200]}\n{piece}" for piece in out[:most]]


def conversation(rows: list[tuple]) -> tuple[str, list[str]]:
    """One thread on one day. `rows`: (direction, contact, address, body) in order. Returns (with whom, pieces)."""
    who = next((c for d, c, _, _ in rows if d != "out" and c), None) or rows[0][1] or rows[0][2] or "someone"
    lines = [f"{'I' if d == 'out' else c or a or who}: {said}" for d, c, a, body in rows if (said := tidy(body))]
    return who, chunks(f"Messages with {who}", lines)


def mail(sender: str | None, subject: str | None, body: str | None) -> str:
    return f"Email from {sender or 'unknown'}\n{tidy(subject)[:200]}\n{tidy(body)[:MAIL]}"[:WHOLE]


def joined(*parts) -> str:
    return "\n".join(t for p in parts if (t := tidy(p)))[:WHOLE]


# ---------- what there is to index: (source, ref, piece, time, text) ----------
def list_messages(conn):
    rows = conn.execute(
        f"select channel, {THREAD} as thread, (ts at time zone %s)::date as day, ts, direction, contact, address, body "
        "from messages where body <> '' order by 1, 2, 3, ts, id", (TZ,))
    key, group, first = None, [], None

    def done():
        ref = json.dumps([key[0], key[1], key[2].isoformat()])
        return [("message", ref, i, first, text) for i, text in enumerate(conversation(group)[1])]

    for channel, thread, day, ts, direction, contact, address, body in rows:
        if (channel, thread, day) != key:
            if key:
                yield from done()
            key, group, first = (channel, thread, day), [], ts
        group.append((direction, contact, address, body))
    if key:
        yield from done()


def list_emails(conn):
    for eid, ts, name, addr, subject, body in conn.execute(
            "select id, ts, from_name, from_addr, subject, body from emails where not is_spam and not is_trash"):
        yield "email", str(eid), 0, ts, mail(name or addr, subject, body)


def list_proton(_conn):
    import duckdb

    con = duckdb.connect(GOLD_DB, read_only=True)
    try:
        rows = con.execute(
            "select e.message_id, e.local_date, e.from_name, e.from_addr, e.subject, p.body_text from silver_emails e "
            "join read_parquet(?, union_by_name=true) p using (message_id) where not e.is_spam and not e.is_trash",
            [MAIL_PARTS]).fetchall()
    finally:
        con.close()
    zone = zoneinfo.ZoneInfo(TZ)
    for mid, day, name, addr, subject, body in {r[0]: r for r in rows}.values():
        yield "proton", mid, 0, dt.datetime.combine(day, dt.time(12), zone), mail(name or addr, subject, body)


def list_calendar(conn):
    for ts, summary, location, description in conn.execute(
            "select distinct on (start_ts, summary) start_ts, summary, location, description from calendar_events "
            "order by start_ts, summary, id"):
        text = joined(summary, location, description)
        if text:
            yield "calendar", json.dumps([ts.astimezone(dt.timezone.utc).isoformat(), summary]), 0, ts, f"Calendar event\n{text}"[:WHOLE]


def list_tasks(conn):
    for tid, ts, title, project, content in conn.execute(
            "select id, coalesce(completed_at, due_at, start_at), title, project, content from tasks where gone_at is null"):
        text = joined(title, project, content)
        if text:
            yield "task", tid, 0, ts, f"Task\n{text}"[:WHOLE]


def list_chats(conn):
    for chat, mid, ts, role, title, content in conn.execute(
            "select m.chat_id, m.id, m.ts, m.role, c.title, m.content from ai_messages m join ai_chats c on c.id = m.chat_id "
            "where c.gone_at is null"):
        text = tidy(content)
        if text:
            asked = "I asked" if role == "user" else "the model answered"
            yield "chat", json.dumps([chat, mid]), 0, ts, f"AI chat: {tidy(title)[:200]}\n{asked}: {text}"[:WHOLE]


LISTS = {"message": list_messages, "email": list_emails, "proton": list_proton,
         "calendar": list_calendar, "task": list_tasks, "chat": list_chats}


# ---------- indexing ----------
def digest(text: str) -> bytes:
    return hashlib.sha256(text.encode("utf-8", "replace")).digest()


def literal(vector: list[float]) -> str:
    return "[" + ",".join(f"{v:.7g}" for v in vector) + "]"


def plan(wanted: list[tuple], have: dict, listed: set) -> tuple[list[tuple], list[tuple]]:
    """(pieces to index, newest first; keys to remove). Nothing is removed from a source that could not be read."""
    keys = {(w[0], w[1], w[2]) for w in wanted}
    todo = [w for w in wanted if have.get((w[0], w[1], w[2])) != digest(w[4])]
    todo.sort(key=lambda w: w[3].timestamp() if w[3] else 0, reverse=True)
    return todo, [k for k in have if k[0] in listed and k not in keys]


def vectors(texts: list[str]) -> list:
    """A piece the model refuses is kept without numbers, so it is not tried again until it changes."""
    try:
        return llm.embed(texts)
    except llm.Rejected:
        if len(texts) == 1:
            return [None]
        return [v for t in texts for v in vectors([t])]


def index(conn, until: float) -> dict:
    wanted: list[tuple] = []
    listed: set = set()
    unread = []
    for source, lister in LISTS.items():
        try:
            wanted += list(lister(conn))
            listed.add(source)
        except Exception as exc:  # analytics being rebuilt: the rest can still be indexed
            unread.append(f"{source} ({type(exc).__name__})")
    have = {(s, r, c): bytes(h) for s, r, c, h in conn.execute("select source, ref, chunk, hash from embeddings")}
    todo, gone = plan(wanted, have, listed)
    with conn.cursor() as cur:
        cur.executemany("delete from embeddings where source = %s and ref = %s and chunk = %s", gone)
    done = refused = 0
    error = None
    try:
        while done < len(todo) and time.monotonic() < until:
            batch = todo[done:done + BATCH]
            got = vectors([w[4] for w in batch])
            with conn.transaction(), conn.cursor() as cur:
                cur.executemany(
                    "insert into embeddings (source, ref, chunk, ts, hash, vec) values (%s, %s, %s, %s, %s, %s::vector) "
                    "on conflict (source, ref, chunk) do update set ts = excluded.ts, hash = excluded.hash, "
                    "vec = excluded.vec, made = now()",
                    [(s, r, c, ts, digest(text), literal(v) if v else None) for (s, r, c, ts, text), v in zip(batch, got)])
            done += len(batch)
            refused += sum(1 for v in got if v is None)
    except llm.Unavailable as exc:
        error = str(exc)
    return {"pieces": len(wanted), "indexed": done, "waiting": len(todo) - done, "removed": len(gone),
            "refused": refused, **({"unread": unread} if unread else {}), **({"error": error} if error else {})}


# ---------- searching ----------
def nearest(conn, vector: str, source: str, a, b, threads: list[str] | None = None, most: int = 8) -> list[dict]:
    """`conn` returns rows as dicts. The pieces closest to the question, in a time span if one is given."""
    only = "and ref::jsonb->>1 = any(%(threads)s)" if threads is not None else ""
    rows = conn.execute(
        "select source, ref, chunk, 1 - (vec <=> %(q)s::vector) as score from embeddings "
        "where source = %(s)s and vec is not null and (%(a)s::timestamptz is null or ts >= %(a)s) "
        f"and (%(b)s::timestamptz is null or ts < %(b)s) {only} order by vec <=> %(q)s::vector limit %(n)s",
        {"q": vector, "s": source, "a": a, "b": b, "threads": threads, "n": most}).fetchall()
    return [r for r in rows if r["score"] >= FLOOR]


def main() -> int:
    import psycopg

    import pull

    if not llm.configured():
        print("no model key: nothing to do")
        return 0
    until = time.monotonic() + BUDGET_S
    with psycopg.connect(os.environ.get("PG_DSN", "dbname=panopticon"), autocommit=True) as conn:
        detail = index(conn, until)
        pull.note(conn, "meaning", "error" not in detail, json.dumps(detail))
    print(json.dumps(detail))
    return 1 if "error" in detail else 0


if __name__ == "__main__":
    sys.exit(main())
