#!/usr/bin/env python3
"""The user's own Open WebUI chats. Read only.

Nothing about other users, not even metadata (decision D7). Only two routes are ever called: the
chat list of the key's owner and one chat from that list (Open WebUI refuses API keys on "who am
I"). The owner is therefore the one account every listed chat belongs to: if two different owners
ever appear, or one other than before, nothing at all is kept. The key may belong to an
administrator; the admin routes (/chats/all/db, /chats/list/user/...) are never used."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
import urllib.parse

import pull

BASE = os.environ.get("OPENWEBUI_URL", "http://127.0.0.1:8080")
ID_RE = re.compile(r"[A-Za-z0-9_-]{1,100}")
MAX_PAGES = 2000


def when(value) -> dt.datetime | None:
    """Epoch time; chats use seconds, some newer fields finer units."""
    if not isinstance(value, (int, float)) or value <= 0:
        return None
    while value > 1e11:
        value /= 1000
    return dt.datetime.fromtimestamp(value, dt.timezone.utc)


def text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):  # parts: text and attachments
        return "\n".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    return ""


def messages(chat: dict) -> list[dict]:
    """Every branch of the conversation, including answers that were regenerated."""
    body = chat.get("chat") or {}
    found = ((body.get("history") or {}).get("messages")) or {}
    listed = list(found.items()) if found else [(m.get("id") or str(i), m) for i, m in enumerate(body.get("messages") or [])]
    out = []
    for key, m in listed:
        if not isinstance(m, dict) or m.get("role") not in ("user", "assistant"):
            continue
        text = text_of(m.get("content")).replace("\x00", "")
        if text.strip():
            out.append({"chat_id": chat["id"], "id": str(key)[:100], "ts": when(m.get("timestamp")) or when(chat.get("created_at")),
                        "role": m["role"], "model": (m.get("model") or None), "content": text[:100000]})
    return out


def listing(get) -> dict:
    """{chat id: updated_at} for every chat of the key's owner."""
    out: dict = {}
    for page in range(1, MAX_PAGES):
        got = get("/api/v1/chats/list", page=page, include_pinned="true", include_folders="true", status="all")
        if not isinstance(got, list):
            raise pull.Refused("Open WebUI gave an unexpected chat list")
        new = {c["id"]: int(c.get("updated_at") or 0) for c in got if ID_RE.fullmatch(str(c.get("id") or "")) and c["id"] not in out}
        if not new:
            return out
        out.update(new)
    raise pull.Refused("Open WebUI chat list did not end")


def read_chat(get, chat_id: str) -> dict:
    chat = get(f"/api/v1/chats/{urllib.parse.quote(chat_id, safe='')}")
    if not isinstance(chat, dict) or chat.get("id") != chat_id or not chat.get("user_id"):
        raise pull.Refused("Open WebUI gave an unexpected chat")
    return chat


def store(conn, chat: dict, updated: int) -> int:
    rows = messages(chat)
    with conn.transaction():
        conn.execute(
            "insert into ai_chats (id, owner, title, created_at, updated_at, updated_raw) "
            "values (%(id)s, %(owner)s, %(title)s, %(c)s, %(u)s, %(raw)s) "
            "on conflict (id) do update set owner=excluded.owner, title=excluded.title, created_at=excluded.created_at, "
            "updated_at=excluded.updated_at, updated_raw=excluded.updated_raw, seen_at=now(), gone_at=null",
            {"id": chat["id"], "owner": chat["user_id"], "title": (chat.get("title") or "")[:500],
             "c": when(chat.get("created_at")), "u": when(chat.get("updated_at")), "raw": updated})
        conn.execute("delete from ai_messages where chat_id = %s", (chat["id"],))
        with conn.cursor() as cur:
            cur.executemany("insert into ai_messages (chat_id, id, ts, role, model, content) values "
                            "(%(chat_id)s, %(id)s, %(ts)s, %(role)s, %(model)s, %(content)s)", rows)
    return len(rows)


def sync(conn, get) -> dict:
    there = listing(get)
    counts = {"chats": len(there), "read": 0, "messages": 0, "gone": 0}
    with conn.transaction():  # all or nothing: a second owner undoes the whole reading
        here = dict(conn.execute("select id, updated_raw from ai_chats where gone_at is null").fetchall())
        owners = {r[0] for r in conn.execute("select distinct owner from ai_chats").fetchall()}
        for chat_id, updated in there.items():
            if here.get(chat_id) == updated:
                continue
            chat = read_chat(get, chat_id)
            owners.add(chat["user_id"])
            if len(owners) > 1:
                raise pull.Refused("chats of more than one account appeared (was the key changed?): nothing was kept")
            counts["messages"] += store(conn, chat, updated)
            counts["read"] += 1
        if there:  # an empty answer is more likely a fault than every chat deleted
            counts["gone"] = conn.execute("update ai_chats set gone_at = now() where gone_at is null and not id = any(%s)",
                                          (list(there),)).rowcount
    return counts


def main() -> int:
    import psycopg

    with psycopg.connect(pull.PG_DSN, autocommit=True) as conn:
        key = pull.secret("OPENWEBUI_API_KEY")
        if not key:
            pull.note(conn, "openwebui", False, "waiting for OPENWEBUI_API_KEY (your own account's key) in Infisical "
                      "(secrets store, folder /openwebui)")
            print("no key yet")
            return 0
        try:
            counts = sync(conn, pull.client("Open WebUI", BASE, f"Bearer {key}"))
        except pull.Refused as exc:
            pull.note(conn, "openwebui", False, str(exc))
            print(exc)
            return 1
        pull.note(conn, "openwebui", True, f"{counts['chats']} chats; {counts['read']} new or changed")
    print(json.dumps(counts))
    return 0


if __name__ == "__main__":
    sys.exit(main())
