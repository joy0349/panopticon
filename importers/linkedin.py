"""LinkedIn "Get a copy of your data" archive (the basic one, a ZIP of CSV files). Pure code, unit-testable.

What an archive holds, and what is done with it:
  Connections.csv   people you are connected to                     -> connections (source linkedin)
  messages.csv      conversations, both sides                       -> messages    (channel linkedin)
Left out on purpose and named in the import note: everything else (positions, education, posts, reactions, ads,
logins, e-mail addresses of contacts, ...). The archive stays in bronze, so any of it can be added later.
Whose archive it is comes from the messages: the sender of the SENT folder, else the profile that takes part in the
most conversations. Without messages, or on a tie, there is no owner: the account stays empty and direction is "other".
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import re
import zipfile
from collections import Counter
from collections.abc import Iterator

import parsers
import takeout

UTC = dt.timezone.utc
HANDLE_RE = re.compile(r"linkedin\.com/in/([^/?#\s,]+)", re.I)
CONNECTIONS = "connections.csv"
MESSAGES = "messages.csv"
NOT_IMPORTED = "everything except connections and messages (kept in the archive)"


def handle(url) -> str | None:
    m = HANDLE_RE.search(url or "")
    return m.group(1).lower() if m else None


def handles(urls) -> list[str]:
    return [h for h in (handle(u) for u in re.split(r"[,\s]+", urls or "")) if h]


def when(value, *, date_only: bool = False) -> dt.datetime | None:
    """'2023-05-01 12:34:56 UTC', ISO, or (connections) '05 Mar 2021'. UTC unless told."""
    v = (value or "").strip().removesuffix(" UTC").removesuffix("Z")
    for fmt in (("%d %b %Y", "%b %Y") if date_only else ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M")):
        try:
            t = dt.datetime.strptime(v, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
        return t if takeout.plausible(t) else None
    return None


def read_rows(raw: bytes) -> Iterator[dict]:
    """CSV rows keyed by lowercased header. Newer exports put a "Notes:" block above the header row."""
    lines = raw.decode("utf-8-sig", "replace").splitlines(keepends=True)
    start = next((i for i, ln in enumerate(lines) if len(next(csv.reader([ln]), [])) >= 3), len(lines))
    for row in csv.DictReader(io.StringIO("".join(lines[start:]))):
        yield {(k or "").strip().lower(): (v or "") for k, v in row.items() if k}


def find(zf: zipfile.ZipFile, base: str) -> str | None:
    return next((i.filename for i in zf.infolist() if not i.is_dir() and i.filename.rsplit("/", 1)[-1].lower() == base), None)


def read_member(zf: zipfile.ZipFile, base: str) -> list[dict]:
    member = find(zf, base)
    return list(read_rows(parsers.read_member(zf, member))) if member else []


def clear_winner(counts: Counter) -> str | None:
    ranked = counts.most_common(2)
    if not ranked or (len(ranked) > 1 and ranked[0][1] == ranked[1][1]):
        return None  # none, or a tie: better unknown than wrong
    return ranked[0][0]


def owner_of(rows: list[dict]) -> str | None:
    """Who wrote the messages in the SENT folder; failing that, the profile in the most conversations
    (sender or recipient: you are in all of yours)."""
    sent = Counter(h for r in rows if (r.get("folder") or "").strip().upper() == "SENT" and (h := handle(r.get("sender profile url"))))
    if (found := clear_winner(sent)):
        return found
    seen: dict[str, set] = {}
    for r in rows:
        cid = r.get("conversation id")
        for h in [handle(r.get("sender profile url")), *handles(r.get("recipient profile urls"))]:
            if h and cid:
                seen.setdefault(h, set()).add(cid)
    return clear_winner(Counter({h: len(c) for h, c in seen.items()}))


def owner(zf: zipfile.ZipFile) -> str | None:
    return owner_of(read_member(zf, MESSAGES))


def connection_rows(rows: list[dict]) -> Iterator[tuple[str, dict]]:
    for r in rows:
        h = handle(r.get("url"))
        if not h:
            continue
        name = takeout.clean(" ".join(p for p in (r.get("first name", "").strip(), r.get("last name", "").strip()) if p), 300)
        yield "connection", {"source": "linkedin", "relation": "connection", "username": h, "name": name or None,
                             "url": f"https://www.linkedin.com/in/{h}", "since": when(r.get("connected on"), date_only=True),
                             "dedupe": parsers.dedupe_key("linkedin", "connection", h)}


def message_rows(rows: list[dict], me: str | None) -> Iterator[tuple[str, dict]]:
    for r in rows:
        ts = when(r.get("date"))
        cid = (r.get("conversation id") or "").strip()
        sender = handle(r.get("sender profile url"))
        if ts is None or not cid:
            continue
        subject, content = (r.get("subject") or "").strip(), (r.get("content") or "").strip()
        body = takeout.clean("\n".join(p for p in (subject, content) if p), 20000)
        if not body:
            continue
        others = handles(r.get("recipient profile urls"))
        direction = "other" if me is None else "out" if sender == me else "in"
        one_to_one = len(others) == 1  # a group message lists every other member as a recipient
        if direction == "in":
            counterpart, contact = sender, r.get("from")
        elif direction == "out":
            counterpart = others[0] if one_to_one else None
            contact = r.get("to") if one_to_one else (r.get("conversation title") or r.get("to"))
        else:
            counterpart, contact = None, r.get("conversation title") or r.get("from")
        # one-to-one: the other person's profile; groups and unknowns keep the conversation id
        address = f"li:{counterpart}" if counterpart and one_to_one else f"li-conv:{cid}"
        digest = hashlib.sha256(content.encode()).hexdigest()[:16]
        yield "message", {"ts": ts, "channel": "linkedin", "direction": direction, "address": address,
                          "contact": takeout.clean(contact, 300) or None, "body": body, "source": "linkedin",
                          "dedupe": parsers.dedupe_key("linkedin", cid, ts.isoformat(), sender, digest)}


def export(path, name) -> Iterator[tuple[str | None, object]]:
    """(label, parse) per unit of work, then (None, closing remark). Same contract as the other archive walkers."""
    with zipfile.ZipFile(path) as zf:
        conns, msgs = read_member(zf, CONNECTIONS), read_member(zf, MESSAGES)
        if not find(zf, CONNECTIONS) and not find(zf, MESSAGES):
            raise ValueError("this does not look like a LinkedIn data archive (no Connections.csv or messages.csv)")
        me = owner_of(msgs)
        yield "Connections.csv", lambda: connection_rows(conns)
        yield "messages.csv", lambda: message_rows(msgs, me)
        yield None, f"not imported: {NOT_IMPORTED}"
