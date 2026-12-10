"""Hinge "Download my data" archive (a ZIP of one CSV file per record type). Pure code, unit-testable.

What an archive holds, and what is done with it. Only the time and the kind of each event are kept:
  match_likes/match_likes.csv        likes sent                                -> hinge_events kind like
  match_skips/match_skips.csv        passes                                    -> kind skip
  match_blocks/match_blocks.csv      blocks                                    -> kind block
  match_roses/match_roses.csv        roses sent                                -> kind rose
  chat_message/chat_message.csv      messages sent and received                -> kind sent / received, and one
                                     `chat` per match at its first message (a new conversation)
Never read or stored: message text, comments, tips, match ids, names, photos and videos, the profile history (it holds
e-mail, phone, birthday, location and device), HTTP logs, purchases, consent and verification records. Nothing here
reaches the messages, people or Ask tables: the events have a table of their own and no Ask view.
The archive stays in bronze, so any of it can be added later. There is no owner: the account stays empty.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import zipfile
from collections import defaultdict
from collections.abc import Iterator

import parsers
import takeout

UTC = dt.timezone.utc
# CSV file (by base name) -> event kind
SIMPLE = {"match_likes.csv": "like", "match_skips.csv": "skip", "match_blocks.csv": "block", "match_roses.csv": "rose"}
CHAT = "chat_message.csv"
CHAT_ACTIONS = {"sent": "sent", "received": "received"}
KINDS = ("like", "skip", "block", "rose", "sent", "received", "chat")
NOT_IMPORTED = ("everything except the time of each like, skip, block, rose and message (message text, comments, "
                "names, photos, profile history and logs are kept in the archive only)")


def find(zf: zipfile.ZipFile, base: str) -> str | None:
    return next((i.filename for i in zf.infolist() if not i.is_dir() and i.filename.rsplit("/", 1)[-1].lower() == base), None)


def read_rows(zf: zipfile.ZipFile, base: str) -> list[dict]:
    member = find(zf, base)
    if not member:
        return []
    text = parsers.read_member(zf, member).decode("utf-8-sig", "replace")
    return list(csv.DictReader(io.StringIO(text)))


def when(value) -> dt.datetime | None:
    try:
        ts = dt.datetime.fromisoformat((value or "").strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    ts = ts if ts.tzinfo else ts.replace(tzinfo=UTC)
    return ts if takeout.plausible(ts) else None


class Keys:
    """Same-instant events of one kind get 0, 1, ... so each keeps its own row and a repeat export adds nothing."""

    def __init__(self):
        self.seen: dict[tuple, int] = defaultdict(int)

    def row(self, kind: str, ts: dt.datetime) -> tuple[str, dict]:
        n = self.seen[(kind, ts)]
        self.seen[(kind, ts)] += 1
        return "hinge_event", {"ts": ts, "kind": kind, "dedupe": parsers.dedupe_key("hinge", kind, ts.isoformat(), n)}


def simple_rows(rows: list[dict], kind: str) -> Iterator[tuple[str, dict]]:
    keys = Keys()
    for ts in sorted(t for t in (when(r.get("timestamp")) for r in rows) if t):
        yield keys.row(kind, ts)


def chat_rows(rows: list[dict]) -> Iterator[tuple[str, dict]]:
    keys = Keys()  # per run of the unit, so a retry numbers the events the same way
    first: dict[str, dt.datetime] = {}
    events = []
    for r in rows:
        ts, kind = when(r.get("timestamp")), CHAT_ACTIONS.get((r.get("action") or "").strip().lower())
        if not ts or not kind:
            continue
        events.append((ts, kind))
        match = r.get("match_id") or ""  # only to find each conversation's first message; never stored
        if match and (match not in first or ts < first[match]):
            first[match] = ts
    for ts, kind in sorted(events):
        yield keys.row(kind, ts)
    for ts in sorted(first.values()):
        yield keys.row("chat", ts)


def export(path, name) -> Iterator[tuple[str | None, object]]:
    """(label, parse) per unit of work, then (None, closing remark). Same contract as the other archive walkers."""
    with zipfile.ZipFile(path) as zf:
        found = {base: find(zf, base) for base in (*SIMPLE, CHAT)}
        if not found[CHAT] and not any(found[b] for b in SIMPLE):
            raise ValueError("this does not look like a Hinge archive (no chat_message.csv or match_likes.csv)")
        for base, kind in SIMPLE.items():
            if found[base]:
                rows = read_rows(zf, base)
                yield base, lambda rows=rows, kind=kind: simple_rows(rows, kind)
        if found[CHAT]:
            rows = read_rows(zf, CHAT)
            yield CHAT, lambda: chat_rows(rows)
        yield None, f"not imported: {NOT_IMPORTED}"
