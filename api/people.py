"""People profiles: one entry per person, holding every identifier they appear under.

Identifiers (a phone number, an email address, an Immich face group, an Instagram name) are linked
automatically only when a source states they belong together: one contact card, or the very same
number or address seen in two places. Names that merely look alike become suggestions to review.
Once an identifier belongs to a person, a refresh never moves it, so decisions made here (merge,
separate, "not the same") are never undone.

(No `from __future__ import annotations`: FastAPI must see the real `Request` type in register().)
"""
import datetime as dt
import difflib
import json
import os
import re
import threading
import time
import unicodedata
import zipfile
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

import facehints

PG_DSN = os.environ.get("PG_DSN", "dbname=panopticon")
IMMICH_DB_HOST = os.environ.get("IMMICH_DB_HOST", "127.0.0.1")
IMMICH_DB_USER = os.environ.get("IMMICH_DB_USER", "panopticon_ro")
DEFAULT_TZ = os.environ.get("DEFAULT_TZ", "UTC")
WINDOWS = (30, 90, 365)  # days: how much happened lately (the columns recent_* )
STALE_AFTER = 3600  # seconds before opening the list starts a new refresh
MENTION_GAP = 600   # seconds between scans of message bodies for names (api/mentions.py)

# where a name came from: the higher number wins
RANK = {"manual": 100, "immich": 90, "contact": 80, "synced": 60, "linkedin": 55, "sms": 50, "discord": 45, "instagram": 40, "follow": 30,
        "email": 20, "raw": 0}
PHONE_RE = re.compile(r"^\+\d{8,15}$")
EMAIL_RE = re.compile(r"^[^@\s,~<>]+@[^@\s,~<>]+\.[a-z]{2,}$")
FIRST_NAME = 0.8  # the score of a match on the first name alone
# addresses a program reads: unsubscribe and no-reply boxes, and one-off addresses made of random hex;
# and Google RCS: <code>@rcs.google.com names a group chat (a person is always a phone number there), bot.rcs.google.com a business
AUTOMATED_RE = re.compile(r"unsubscribe|no[-_.]?reply|do[-_.]?not[-_.]?reply|mailer-daemon|^bounces?[+@-]"
                          r"|[0-9a-f]{20,}[^@]*@|@(?:[a-z0-9-]+\.)?rcs\.google\.com$|@rbm\.goog")
GENERIC = {"instagram user", "instagram", "facebook user", "unknown", "meta ai", "deleted"}

Key = tuple[str, str]  # (kind, value)


@dataclass
class Group:
    """Identifiers one source says belong together."""
    keys: list[Key]
    name: str | None = None
    source: str = "raw"
    labels: dict = field(default_factory=dict)


def norm(name: str | None) -> str:
    """A name reduced for comparison: lower case, no accents, emoji or punctuation."""
    text = unicodedata.normalize("NFKD", name or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    return " ".join("".join(c if c.isalnum() else " " for c in text).split())


def usable(name: str | None) -> bool:
    n = norm(name)
    return bool(n) and n not in GENERIC and any(c.isalpha() for c in n)


def automated(address: str) -> bool:
    return bool(AUTOMATED_RE.search(address.lower()))


def reachable(kind: str, value: str) -> bool:
    """Short codes, sender words and group addresses are not people."""
    if kind == "phone":
        return bool(PHONE_RE.match(value))
    if kind == "email":
        return bool(EMAIL_RE.match(value)) and not automated(value)
    return True


def address_key(address: str) -> Key | None:
    if address.startswith("dm:"):  # a Discord one-to-one conversation: the other person's user id
        return ("discord", address[3:]) if address[3:].isdigit() else None
    if address.startswith("li:"):  # a LinkedIn one-to-one conversation: the other person's profile handle
        handle = address[3:].strip().lower()
        return ("linkedin", handle) if handle and not any(c.isspace() for c in handle) else None
    kind ="email" if "@" in address else "phone"
    value = address.strip().lower() if kind == "email" else address.strip()
    return (kind, value) if reachable(kind, value) else None


class Union:
    """Groups that share an identifier are one group."""

    def __init__(self):
        self.parent: dict = {}

    def find(self, k):
        self.parent.setdefault(k, k)
        while self.parent[k] != k:
            self.parent[k] = self.parent[self.parent[k]]
            k = self.parent[k]
        return k

    def join(self, a, b):
        self.parent[self.find(a)] = self.find(b)


def combine(groups: list[Group]) -> list[Group]:
    union = Union()
    for g in groups:
        for k in g.keys:
            union.join(g.keys[0], k)
    merged: dict = {}
    for g in sorted(groups, key=lambda g: -RANK[g.source]):
        if not g.keys:
            continue
        m = merged.setdefault(union.find(g.keys[0]), Group([], None, "raw"))
        for k in g.keys:
            if k not in m.keys:
                m.keys.append(k)
            if g.labels.get(k) and not m.labels.get(k):
                m.labels[k] = g.labels[k]
        if m.name is None and usable(g.name):
            m.name, m.source = g.name.strip(), g.source
    return list(merged.values())


@dataclass
class Plan:
    new: list[Group] = field(default_factory=list)               # people to create
    attach: list[tuple[int, Key, str | None]] = field(default_factory=list)
    rename: list[tuple[int, str, int]] = field(default_factory=list)
    conflicts: set = field(default_factory=set)                  # pairs of people one source joins


def plan(groups: list[Group], owner: dict[Key, int], ranks: dict[int, int]) -> Plan:
    """What a refresh has to add, given who already holds which identifier."""
    out = Plan()
    ranks = dict(ranks)
    for g in combine(groups):
        holders = sorted({owner[k] for k in g.keys if k in owner})
        if not holders:
            out.new.append(g)
            continue
        target = holders[0]
        for other in holders[1:]:
            out.conflicts.add((target, other))
        for k in g.keys:
            if k not in owner:
                out.attach.append((target, k, g.labels.get(k)))
        if g.name and len(holders) == 1 and RANK[g.source] > ranks.get(target, 0):
            out.rename.append((target, g.name, RANK[g.source]))
            ranks[target] = RANK[g.source]
    return out


def face_defaults(faces: list[dict]) -> dict[int, str]:
    """person -> the name Immich gave them. With several named faces, the one in the most photos."""
    out: dict[int, str] = {}
    for r in sorted(faces, key=lambda r: (-r["items"], r["value"])):
        if usable(r["label"]):
            out.setdefault(r["person_id"], r["label"].strip())
    return out


def fallback_name(g: Group) -> str:
    for k in g.keys:
        if g.labels.get(k):
            return g.labels[k]
    kind, value = g.keys[0]
    return value if kind != "immich" else "Unnamed face"


def likeness(a: list[str], b: list[str]) -> tuple[float, str] | None:
    """How alike two names are, as word lists (see norm). None: not alike enough to ask about."""
    if not a or not b:
        return None
    joined_a, joined_b = "".join(a), "".join(b)
    if len(a) > 1 and sorted(a) == sorted(b):
        return 3.0, "same full name"
    if joined_a == joined_b:
        return (2.5, "same name, spaced differently") if len(a) != len(b) else (1.5, "same one-word name")
    if len(a) > 1 and len(b) > 1:
        if set(a) < set(b) or set(b) < set(a):
            return 2.2, "one name contains the other"
        short, long = sorted((a[0], b[0]), key=len)
        if a[-1] == b[-1] and len(short) >= 3 and long.startswith(short):
            return 1.9, "short form of the first name"
    if min(len(joined_a), len(joined_b)) >= 7:
        match = difflib.SequenceMatcher(None, joined_a, joined_b)
        if match.real_quick_ratio() >= 0.87 and match.quick_ratio() >= 0.87 and match.ratio() >= 0.87:
            return 2.0, "similar spelling"
    if (len(a) == 1) != (len(b) == 1):
        one, many = (a, b) if len(a) == 1 else (b, a)
        if len(one[0]) >= 3 and one[0] == many[0]:
            return FIRST_NAME, "same first name"
    return None


def words(person: dict) -> list[list[str]]:
    return [list(t) for t in {tuple(norm(n).split()) for n in person["names"] if usable(n)}]


def compare(a: dict, b: dict) -> tuple[float, str] | None:
    """The best reason to think two people are one. People: id, names, handles, weight."""
    found = [r for x in a["words"] for y in b["words"] if (r := likeness(x, y))]
    for one, other in ((a, b), (b, a)):
        for handle in one["handles"]:
            bare = "".join(c for c in handle.casefold() if c.isalpha())
            if len(bare) >= 7 and any(len(t) > 1 and "".join(t) == bare for t in other["words"]):
                found.append((2.4, "username spells the name"))
    return max(found, default=None)


def blocks(person: dict) -> set[str]:
    """Only people sharing one of these are compared: everyone against everyone is too slow."""
    out = set()
    for t in person["words"]:
        out.update(w for w in t if len(w) >= 3)
        out.add("=" + "".join(t))
        out.add("^" + "".join(t)[:4])
    for handle in person["handles"]:
        bare = "".join(c for c in handle.casefold() if c.isalpha())
        if len(bare) >= 7:
            out.update(("=" + bare, "^" + bare[:4]))
    return out


def ranked(pairs: dict, weight: dict, limit: int) -> list[dict]:
    ordered = sorted(pairs.items(),
                     key=lambda kv: (-kv[1][0], -(weight.get(kv[0][0], 0) + weight.get(kv[0][1], 0)), kv[0]))
    return [{"a": a, "b": b, "reason": reason, "score": score}
            for (a, b), (score, reason) in ordered if a in weight and b in weight][:limit]


def suggest(people: list[dict], rejected: set, stored: set, limit: int = 200, extra: dict | None = None) -> list[dict]:
    """Pairs that look like one person, across everyone."""
    people = [{**p, "words": words(p)} for p in people]
    table: dict = {}
    for p in people:
        for key in blocks(p):
            table.setdefault(key, []).append(p)
    pairs: dict = {}
    seen: set = set()
    for members in table.values():
        if len(members) > 60:
            continue
        for i, a in enumerate(members):
            for b in members[i + 1:]:
                key = (min(a["id"], b["id"]), max(a["id"], b["id"]))
                if key[0] == key[1] or key in seen or key in rejected:
                    continue
                seen.add(key)
                result = compare(a, b)
                # a shared first name says little when many people have it
                if result and not (result[0] == FIRST_NAME and len(members) > 3):
                    pairs[key] = result
    for key, result in (extra or {}).items():
        if key not in rejected:
            pairs[key] = max(result, pairs.get(key, result))
    for key in stored - rejected:
        pairs[key] = (4.0, "one contact card lists both")
    return ranked(pairs, {p["id"]: p["weight"] for p in people}, limit)


def suggest_for(person: int, people: list[dict], rejected: set, stored: set, limit: int = 20,
                extra: dict | None = None) -> list[dict]:
    """Everyone who might be this person, including those sharing only a first name."""
    everyone = {p["id"]: {**p, "words": words(p)} for p in people}
    if person not in everyone:
        return []
    mine = everyone[person]
    pairs: dict = {}
    for other in everyone.values():
        key = (min(person, other["id"]), max(person, other["id"]))
        if other["id"] != person and key not in rejected and (result := compare(mine, other)):
            pairs[key] = result
    for key, result in (extra or {}).items():
        if person in key and key not in rejected:
            pairs[key] = max(result, pairs.get(key, result))
    for key in stored - rejected:
        if person in key:
            pairs[key] = (4.0, "one contact card lists both")
    return ranked(pairs, {i: p["weight"] for i, p in everyone.items()}, limit)


# ---------- Instagram handles and display names ----------
def meta_text(value: str) -> str:
    """Meta writes non-ASCII text as UTF-8 bytes escaped one by one (as importers/meta.py)."""
    try:
        return value.encode("latin-1").decode("utf-8")
    except UnicodeError:
        return value


def stated_names(node, found: dict) -> None:
    """handle -> display name wherever an export lists both ("Username" beside "Name")."""
    if isinstance(node, list):
        for item in node:
            stated_names(item, found)
        return
    if not isinstance(node, dict):
        return
    entries = node.get("dict") or node.get("label_values")
    if isinstance(entries, list):
        here = {e["label"]: e["value"] for e in entries
                if isinstance(e, dict) and isinstance(e.get("label"), str) and isinstance(e.get("value"), str)}
        handle, name = here.get("Username"), here.get("Name")
        if handle and name:
            found[meta_text(handle).lower()] = meta_text(name).replace("\x00", "").strip()[:200]
    for value in node.values():
        if isinstance(value, (dict, list)):
            stated_names(value, found)


def scan_instagram(conn) -> None:
    """Once per export: remember the display names of accounts the owner follows, is followed by,
    or exchanged messages with (by display name). Everyone else in the export is left alone."""
    exports = conn.execute("select id, stored_path from manifest where kind = 'meta-instagram' and status = 'imported' "
                           "and id not in (select manifest_id from ig_scanned) order by id").fetchall()
    for export in exports:
        found: dict = {}
        try:
            with zipfile.ZipFile(export["stored_path"]) as zf:
                for member in zf.namelist():
                    if member.endswith(".json") and "/messages/" not in member:
                        try:
                            stated_names(json.loads(zf.read(member)), found)
                        except ValueError:
                            continue
        except (OSError, zipfile.BadZipFile) as exc:
            print(f"people: export {export['id']} unreadable: {type(exc).__name__}", flush=True)
            continue
        users: dict = {}
        for name in found.values():
            users[name] = users.get(name, 0) + 1
        followed = {r["u"] for r in conn.execute("select distinct lower(username) as u from connections where source = 'instagram'")}
        senders = {r["c"] for r in conn.execute("select distinct contact as c from messages "
                                                "where channel = 'instagram' and contact is not null")}
        with conn.cursor() as cur:
            cur.executemany(
                "insert into ig_profiles (username, name, only_one) values (%s, %s, %s) "
                "on conflict (username) do update set name = excluded.name, only_one = excluded.only_one",
                [(h, n, users[n] == 1) for h, n in found.items() if n and (h in followed or n in senders)])
        conn.execute("insert into ig_scanned (manifest_id) values (%s)", (export["id"],))


def instagram_maps(conn) -> tuple[dict, dict]:
    """(handle -> display name, display name -> handle where only one account in the export has it)."""
    rows = conn.execute("select username, name, only_one from ig_profiles").fetchall()
    return {r["username"]: r["name"] for r in rows}, {r["name"]: r["username"] for r in rows if r["only_one"]}


def instagram_of(kind: str, value: str, label: str | None, by_handle: dict, by_name: dict) -> dict:
    """Handle and display name of one Instagram identifier, as far as the export says.
    `inferred`: the handle is only known because one account has that display name."""
    if kind == "ig_user":
        stated = label if label and label.lower() != value.lower() else None
        return {"handle": value, "display": by_handle.get(value) or stated, "inferred": False}
    handle = by_name.get(value)
    return {"handle": handle, "display": value, "inferred": handle is not None}


def instagram_person(entries: list[tuple], by_handle: dict, by_name: dict) -> list[dict]:
    """The Instagram identifiers of one person, (kind, value, label) each, as handle and display name.
    A person's message name and account were joined already, so they fill each other's gaps."""
    out = [{"kind": k, "value": v, **instagram_of(k, v, label, by_handle, by_name)} for k, v, label in entries]
    accounts = [e for e in out if e["kind"] == "ig_user"]
    names = [e for e in out if e["kind"] == "ig_name"]
    if len(accounts) == 1:
        for e in names:
            if not e["handle"]:
                e["handle"] = accounts[0]["handle"]
        if len(names) == 1 and not accounts[0]["display"]:
            accounts[0]["display"] = names[0]["display"]
    return out


def instagram_lines(people_entries: list[dict]) -> list[dict]:
    """For a list: a message name already shown beside an account is not repeated."""
    accounts = [e for e in people_entries if e["kind"] == "ig_user"]
    return accounts + [e for e in people_entries if e["kind"] == "ig_name"
                       and not any(a["display"] == e["display"] or a["handle"] == e["handle"] for a in accounts)]


# ---------- reading the sources ----------
def message_stats(rows: list[dict]) -> dict[Key, list]:
    """identifier -> [count, first, last] from messages grouped by channel, address, contact, direction.

    An Instagram conversation with a single other voice is that person's: both directions count.
    In a group only what someone sent counts for them."""
    out: dict[Key, list] = {}

    def add(key, n, first, last):
        have = out.get(key)
        out[key] = [n, first, last] if have is None else [have[0] + n, min(have[1], first), max(have[2], last)]

    threads: dict[str, list] = {}
    for r in rows:
        if r["channel"] == "instagram":
            threads.setdefault(r["address"], []).append(r)
        else:
            key = address_key(r["address"])
            if key:
                add(key, r["n"], r["first"], r["last"])
    for items in threads.values():
        voices = {r["contact"] for r in items if r["direction"] == "in" and r["contact"]}
        titles = {r["contact"] for r in items if r["direction"] == "out" and r["contact"]}
        alone = len(voices) == 1 and titles <= voices
        if not voices and len(titles) == 1:  # only ever written to
            voices, alone = titles, True
        for r in items:
            who = next(iter(voices)) if alone else r["contact"] if r["direction"] == "in" else None
            if who and usable(who):
                add(("ig_name", who), r["n"], r["first"], r["last"])
    return out


def discord_people(conn) -> dict[Key, str | None]:
    """{("discord", user id): name} for everyone the Discord package names: people you wrote to one to one, and friends."""
    out: dict[Key, str | None] = {}
    for r in conn.execute("select other_id, other_name from discord_channels where type = 'DM' and other_id is not null"):
        out[("discord", r["other_id"])] = r["other_name"]
    for r in conn.execute("select regexp_replace(url, '^.*/', '') as id, max(nullif(name, '')) as name from connections "
                          "where source = 'discord' and relation = 'friend' group by 1"):
        out[("discord", r["id"])] = r["name"] or out.get(("discord", r["id"]))
    return out


def linkedin_people(conn) -> dict[Key, str | None]:
    """{("linkedin", profile handle): name} for your connections and for everyone you exchanged a one-to-one
    message with. A connection's name wins; a message's contact name fills in for people who are not connections."""
    out: dict[Key, str | None] = {}
    for r in conn.execute("select substr(address, 4) as h, max(nullif(contact, '')) as name from messages "
                          "where channel = 'linkedin' and address like 'li:%' group by 1"):
        out[("linkedin", r["h"].lower())] = r["name"]
    for r in conn.execute("select lower(username) as h, max(nullif(name, '')) as name from connections "
                          "where source = 'linkedin' group by 1"):
        out[("linkedin", r["h"])] = r["name"] or out.get(("linkedin", r["h"]))
    return out


def source_groups(conn) -> tuple[list[Group], dict[Key, list], set]:
    """(groups from the portal database, message and call activity, the owner's own identifiers)."""
    groups: list[Group] = []
    mine: set = set()
    for r in conn.execute("select distinct lower(account) as a from manifest "
                          "where kind = 'meta-instagram' and account is not null"):
        mine.add(("ig_user", r["a"]))
    for r in conn.execute("select distinct lower(account) as a from manifest "
                          "where kind = 'linkedin' and nullif(account, '') is not null"):
        mine.add(("linkedin", r["a"]))
    for r in conn.execute("select source, name, emails, phones from contacts"):
        keys = [("phone", p) for p in r["phones"] if reachable("phone", p)]
        keys += [("email", e.lower()) for e in r["emails"] if reachable("email", e.lower())]
        keys = list(dict.fromkeys(keys))
        if keys:
            groups.append(Group(keys, r["name"], "contact" if r["source"] == "google" else "synced"))

    rows = conn.execute(
        "select channel, address, contact, direction, count(*) as n, min(ts) as first, max(ts) as last "
        "from messages group by 1, 2, 3, 4").fetchall()
    stats = message_stats(rows)
    hints: dict = {}
    for r in rows:
        if r["channel"] != "instagram" and usable(r["contact"]):
            key = address_key(r["address"])
            if key:
                hints.setdefault(key, r["contact"])
    for r in conn.execute("select address, max(contact) as contact, count(*) as n, min(ts) as first, max(ts) as last "
                          "from calls group by address"):
        key = address_key(r["address"])
        if not key:
            continue
        have = stats.get(key)
        stats[key] = [r["n"], r["first"], r["last"]] if have is None else \
            [have[0] + r["n"], min(have[1], r["first"]), max(have[2], r["last"])]
        if usable(r["contact"]):
            hints.setdefault(key, r["contact"])
    for key in stats:
        if key[0] in ("discord", "linkedin"):  # named from the package's own lists below
            continue
        if key[0] == "ig_name":
            groups.append(Group([key], key[1], "instagram"))
        else:
            groups.append(Group([key], hints.get(key), "sms"))
    for key, name in discord_people(conn).items():
        groups.append(Group([key], name, "discord", {key: name}))
    for key, name in linkedin_people(conn).items():
        groups.append(Group([key], name, "linkedin" if name else "raw", {key: name or key[1]}))
    by_handle, _ = instagram_maps(conn)
    for r in conn.execute("select lower(username) as u, max(nullif(name, '')) as name from connections "
                          "where source = 'instagram' group by 1"):
        key = ("ig_user", r["u"])
        name = r["name"] or by_handle.get(r["u"])
        groups.append(Group([key], name or r["u"], "follow" if name else "raw", {key: name or r["u"]}))
    return groups, stats, mine


def recent_counts(conn, mail: list[tuple], known: set, now: dt.datetime) -> dict[Key, list]:
    """identifier -> messages, calls and mails in each of the recent WINDOWS. Who an Instagram
    conversation belongs to is still judged from its whole history."""
    counted = ", ".join(f"count(*) filter (where ts >= %(w{d})s) as r{d}" for d in WINDOWS)
    since = {f"w{d}": now - dt.timedelta(days=d) for d in WINDOWS}
    messages = conn.execute(f"select channel, address, contact, direction, min(ts) as first, max(ts) as last, {counted} "
                            "from messages group by 1, 2, 3, 4", since).fetchall()
    calls = conn.execute(f"select address, {counted} from calls group by address", since).fetchall()
    out: dict[Key, list] = {}

    def add(key, slot, n):
        if n:
            out.setdefault(key, [0] * len(WINDOWS))[slot] += n

    for slot, days in enumerate(WINDOWS):
        for key, stat in message_stats([{**r, "n": r[f"r{days}"]} for r in messages]).items():
            add(key, slot, stat[0])
        for r in calls:
            key = address_key(r["address"])
            if key:
                add(key, slot, r[f"r{days}"])
        lately = [m for m in mail if m[1] >= since[f"w{days}"]]
        for key, stat in mail_groups(lately, known)[1].items():
            add(key, slot, stat[0])
    return out


def mail_rows(conn, gold_db: str) -> list[tuple]:
    """Every message once, from Gmail and Outlook files (portal database) and Proton (analytics tables):
    (id, time, direction, sender, sender name, to, cc, subject)."""
    seen: dict = {}
    for r in conn.execute("select message_id, ts, direction, lower(from_addr) as sender, from_name, to_addrs, cc_addrs, "
                          "subject from emails where not is_trash and not is_spam"):
        seen[r["message_id"]] = (r["message_id"], r["ts"], r["direction"], r["sender"], r["from_name"],
                                 r["to_addrs"], r["cc_addrs"], r["subject"])
    try:
        import duckdb

        con = duckdb.connect(gold_db, read_only=True)
        try:
            for r in con.execute("select message_id, timestamp_utc, direction, lower(from_addr), from_name, to_addrs, "
                                 "cc_addrs, subject from silver_emails where not is_trash and not is_spam").fetchall():
                if r[0] not in seen:
                    seen[r[0]] = (r[0], r[1].replace(tzinfo=dt.timezone.utc), *r[2:])
        finally:
            con.close()
    except Exception as exc:  # being rebuilt: Gmail alone this time
        print(f"people: Proton mail unavailable: {type(exc).__name__}")
    return list(seen.values())


def mail_groups(rows: list[tuple], known: set) -> tuple[list[Group], dict[Key, list], set]:
    """(groups, activity, the owner's addresses). Only people the owner has written to, and
    addresses already on a contact card, count: newsletters and shops are not people."""
    mine = {("email", r[3]) for r in rows if r[2] == "sent" and r[3]}
    wrote_to = {("email", a.strip().lower()) for r in rows if r[2] == "sent" for a in (r[5] or []) + (r[6] or []) if a}
    people = {k for k in wrote_to | known if k[0] == "email" and reachable(*k)} - mine
    stats: dict = {}
    names: dict = {}
    for _, ts, direction, sender, from_name, to, cc, _ in rows:
        others = [sender] if direction == "received" else (to or []) + (cc or [])
        for address in {(a or "").strip().lower() for a in others}:
            key = ("email", address)
            if key not in people:
                continue
            have = stats.get(key)
            stats[key] = [1, ts, ts] if have is None else [have[0] + 1, min(have[1], ts), max(have[2], ts)]
            if direction == "received" and usable(from_name):
                names.setdefault(key, from_name)
    return [Group([k], names.get(k), "email") for k in sorted(people)], stats, mine


def immich_connect():
    import psycopg
    from psycopg.rows import dict_row

    password = os.environ.get("IMMICH_DB_PASSWORD")
    if not password:
        return None
    try:
        return psycopg.connect(host=IMMICH_DB_HOST, dbname="immich", user=IMMICH_DB_USER, password=password,
                               connect_timeout=10, row_factory=dict_row)
    except psycopg.OperationalError:
        return None


def immich_groups() -> tuple[list[Group], dict[Key, list], dict[Key, list]] | None:
    """(face groups, photo activity, photos in each recent window)"""
    conn = immich_connect()
    if conn is None:
        return None
    with conn:
        rows = conn.execute(
            'select p."personGroupId"::text as id, p.name, count(distinct a.id) as n, '
            'min(a."localDateTime") as first, max(a."localDateTime") as last, '
            + "".join(f'count(distinct a.id) filter (where a."localDateTime" >= now() - interval \'{d} days\') as r{d}, '
                      for d in WINDOWS).rstrip(", ") + ' from person p '
            'left join asset_face f on f."personGroupId" = p."personGroupId" and f."deletedAt" is null and f."isVisible" '
            'left join asset a on a.id = f."assetId" and a."deletedAt" is null and a.visibility in (\'timeline\', \'archive\') '
            "where p.name <> '' group by 1, 2").fetchall()
    groups = [Group([("immich", r["id"])], r["name"], "immich", {("immich", r["id"]): r["name"]}) for r in rows]
    return (groups, {("immich", r["id"]): [r["n"], r["first"], r["last"]] for r in rows if r["n"]},
            {("immich", r["id"]): [r[f"r{d}"] for d in WINDOWS] for r in rows if r["n"]})


def refresh(conn, gold_db: str) -> dict:
    """Adds whoever and whatever is new. `conn`: portal database, rows as dicts, in a transaction."""
    conn.execute("select pg_advisory_xact_lock(hashtext('people-refresh'))")
    removed = drop_automated(conn)
    scan_instagram(conn)
    conn.execute("update person_identifiers i set label = g.name from ig_profiles g where i.kind = 'ig_user' "
                 "and i.value = g.username and i.label is distinct from g.name")
    groups, stats, mine = source_groups(conn)
    known = {k for g in groups for k in g.keys}
    all_mail = mail_rows(conn, gold_db)
    mail, mail_stats, my_mail = mail_groups(all_mail, known)
    mine |= my_mail
    faces = immich_groups()
    groups += mail + (faces[0] if faces else [])
    # the owner's identifiers never describe anyone else, even on a card that lists them
    for g in groups:
        g.keys = [k for k in g.keys if k not in mine]
    groups = [g for g in groups if g.keys]
    stats.update(mail_stats)
    stats.update(faces[1] if faces else {})
    recent = recent_counts(conn, all_mail, known | set(mail_stats), dt.datetime.now(dt.timezone.utc))
    recent.update(faces[2] if faces else {})
    # only what counts at all: an own address quiet in a short window would pass for a correspondent
    recent = {k: n for k, n in recent.items() if k in stats}

    me = conn.execute("select id from people where is_self").fetchone()
    me = me["id"] if me else conn.execute(
        "insert into people (name, name_rank, is_self) values ('Me', 0, true) returning id").fetchone()["id"]
    owner = {(r["kind"], r["value"]): r["person_id"]
             for r in conn.execute("select kind, value, person_id from person_identifiers")}
    ranks = {r["id"]: r["name_rank"] for r in conn.execute("select id, name_rank from people")}
    steps = plan(groups, owner, ranks)
    insert = ("insert into person_identifiers (kind, value, person_id, label) values (%s, %s, %s, %s) "
              "on conflict do nothing")
    for k in sorted(mine - set(owner)):
        conn.execute(insert, (*k, me, None))
    for g in steps.new:
        pid = conn.execute("insert into people (name, name_rank) values (%s, %s) returning id",
                           (g.name or fallback_name(g), RANK[g.source] if g.name else 0)).fetchone()["id"]
        with conn.cursor() as cur:
            cur.executemany(insert, [(*k, pid, g.labels.get(k) or g.name) for k in g.keys])
    for pid, key, label in steps.attach:
        conn.execute(insert, (*key, pid, label))
    for pid, name, rank in steps.rename:
        conn.execute("update people set name=%s, name_rank=%s where id=%s and name_rank < %s", (name, rank, pid, rank))
    if faces:  # follow faces renamed in Immich since they were first read
        with conn.cursor() as cur:
            cur.executemany("update person_identifiers set label=%s where kind='immich' and value=%s "
                            "and label is distinct from %s", [(g.name, g.keys[0][1], g.name) for g in faces[0] if g.keys])
    for a, b in steps.conflicts:
        conn.execute("insert into person_pairs (a, b, verdict) values (%s, %s, 'suggested') on conflict do nothing",
                     (min(a, b), max(a, b)))
    # photo counts are kept when Immich could not be asked
    keep = "" if faces else " and kind <> 'immich'"
    conn.execute("update person_identifiers set items = 0, first_ts = null, last_ts = null, recent_30 = 0, "
                 "recent_90 = 0, recent_365 = 0 where (items <> 0 or recent_365 <> 0)" + keep)
    with conn.cursor() as cur:
        cur.executemany("update person_identifiers set items=%s, first_ts=%s, last_ts=%s where kind=%s and value=%s",
                        [(s[0], s[1], s[2], k[0], k[1]) for k, s in stats.items()])
        cur.executemany("update person_identifiers set recent_30=%s, recent_90=%s, recent_365=%s "
                        "where kind=%s and value=%s", [(*n, k[0], k[1]) for k, n in recent.items()])
    store_names(conn, collect_names(conn, all_mail))
    renamed = apply_face_names(conn)  # after the counts: they pick between two faces
    if faces:
        try:
            with conn.transaction(), immich_connect() as library:
                facehints.look_up(conn, library)
        except Exception as exc:
            print(f"people: face lookup failed: {type(exc).__name__}", flush=True)
    conn.execute("insert into people_state (id, refreshed) values (true, now()) "
                 "on conflict (id) do update set refreshed = now()")
    return {"new_people": len(steps.new), "new_identifiers": len(steps.attach), "removed": removed,
            "renamed": renamed, "immich": faces is not None}


# the order spellings and sources are listed in: the first source that names someone sets the spelling
NAME_SOURCES = ["Immich", "Google contact", "Phone contact", "LinkedIn", "Texts", "Calls", "Discord", "Instagram", "Mail"]


def collect_names(conn, all_mail: list[tuple]) -> set[tuple]:
    """{(kind, value, source, name)}: every name a source gives an identifier, not only the one that won."""
    out: set = set()

    def add(key, source, name):
        if key and usable(name) and "@" not in name:
            out.add((key[0], key[1], source, name.strip()))

    for r in conn.execute("select source, name, emails, phones from contacts"):
        source = "Google contact" if r["source"] == "google" else "Phone contact"
        for p in r["phones"]:
            if reachable("phone", p):
                add(("phone", p), source, r["name"])
        for e in r["emails"]:
            if reachable("email", e.lower()):
                add(("email", e.lower()), source, r["name"])
    for table, source in (("messages where channel <> 'instagram'", "Texts"), ("calls where true", "Calls")):
        for r in conn.execute(f"select address, contact from {table} and contact is not null and contact <> '' group by 1, 2"):
            key = address_key(r["address"])
            if key and key[0] in ("phone", "email"):
                add(key, source, r["contact"])
    for _, _, direction, sender, from_name, *_ in all_mail:
        if direction == "received" and sender and reachable("email", sender):
            add(("email", sender), "Mail", from_name)
    labelled = {"immich": "Immich", "ig_user": "Instagram", "discord": "Discord", "linkedin": "LinkedIn"}
    for r in conn.execute("select kind, value, label from person_identifiers where kind = 'ig_name' "
                          "or (label is not null and kind = any(%s))", (list(labelled),)):
        if r["kind"] == "ig_name":  # the display name in direct messages is the identifier itself
            add((r["kind"], r["value"]), "Instagram", r["value"])
        elif (r["label"] or "").strip().lower() != r["value"].lower():  # a handle spelled out is not a name
            add((r["kind"], r["value"]), labelled[r["kind"]], r["label"])
    return out


def store_names(conn, names: set[tuple]) -> None:
    conn.execute("delete from person_names")
    with conn.cursor() as cur:
        cur.executemany("insert into person_names (kind, value, source, name) values (%s, %s, %s, %s) "
                        "on conflict do nothing", sorted(names))


def aliases_of(rows: list[dict], shown: str) -> list[dict]:
    """[{name, sources}]: every other name this person goes by, once however it is spelled or cased.
    `rows`: (source, name) pairs of their identifiers."""
    found: dict[str, dict] = {}
    for r in sorted(rows, key=lambda r: (NAME_SOURCES.index(r["source"]) if r["source"] in NAME_SOURCES else 99, r["name"])):
        key = norm(r["name"])
        if not key or key == norm(shown) or not usable(r["name"]):
            continue
        entry = found.setdefault(key, {"name": r["name"], "sources": []})
        if r["source"] not in entry["sources"]:
            entry["sources"].append(r["source"])
    return sorted(found.values(), key=lambda a: (-len(a["sources"]), a["name"].lower()))


def with_typed(found: list[dict], typed: list[dict], shown: str) -> list[dict]:
    """The aliases a person was given by hand join the ones sources give, once however spelled.
    `typed`: [{name}]; the entry says `typed: true` so the page can offer to remove it."""
    out = {norm(a["name"]): {**a, "typed": False} for a in found}
    for t in typed:
        key = norm(t["name"])
        if not key or key == norm(shown):
            continue
        entry = out.setdefault(key, {"name": t["name"], "sources": [], "typed": False})
        entry["typed"] = True
        if "You" not in entry["sources"]:
            entry["sources"].insert(0, "You")
    return sorted(out.values(), key=lambda a: (not a["typed"], -len(a["sources"]), a["name"].lower()))


def tidy_alias(raw: object) -> str:
    return " ".join(str(raw or "").split()).replace("\x00", "")[:200]


def add_alias(conn, person: int, raw: object) -> None:
    name = tidy_alias(raw)
    if not usable(name) or "@" in name:
        raise LookupError("an alias is a name, with at least one letter")
    if not conn.execute("select 1 from people where id=%s", (person,)).fetchone():
        raise LookupError("no such person")
    conn.execute("insert into person_aliases (person_id, key, name) values (%s, %s, %s) "
                 "on conflict (person_id, key) do update set name = excluded.name", (person, norm(name), name))


def remove_alias(conn, person: int, raw: object) -> None:
    conn.execute("delete from person_aliases where person_id=%s and key=%s", (person, norm(tidy_alias(raw))))


def drop_automated(conn) -> int:
    """Removes program addresses that are already listed, and people who were nothing else."""
    found = [r["value"] for r in conn.execute("select i.value from person_identifiers i join people p on p.id = i.person_id "
                                              "where i.kind = 'email' and not p.is_self") if automated(r["value"])]
    if not found:
        return 0
    touched = [r["person_id"] for r in conn.execute(
        "delete from person_identifiers where kind = 'email' and value = any(%s) returning person_id", (found,))]
    return conn.execute("delete from people p where p.id = any(%s) and p.name_rank < %s and not exists "
                        "(select 1 from person_identifiers i where i.person_id = p.id)",
                        (touched, RANK["manual"])).rowcount


def apply_face_names(conn) -> int:
    """An Immich name is everyone's default, ahead of every source but a name typed here.
    Returns how many people changed name."""
    # a name that came from a face which has since left this person is no longer theirs by right
    conn.execute("update people p set name_rank = 0 where p.name_rank = %s and not p.is_self and not exists "
                 "(select 1 from person_identifiers i where i.person_id = p.id and i.kind = 'immich')",
                 (RANK["immich"],))
    wanted = face_defaults(conn.execute(
        "select person_id, value, label, items from person_identifiers where kind = 'immich'").fetchall())
    changed = 0
    for r in conn.execute("select id, name, name_rank from people where id = any(%s) and not is_self "
                          "and name_rank < %s for update", (list(wanted), RANK["manual"])).fetchall():
        name = wanted[r["id"]]
        if (r["name"], r["name_rank"]) != (name, RANK["immich"]):
            conn.execute("update people set name=%s, name_rank=%s where id=%s", (name, RANK["immich"], r["id"]))
            changed += r["name"] != name
    return changed


# ---------- connections: people in the same picture ----------
SAMPLES = 6  # pictures kept to show for each pair
MAP_PAIRS = 1000  # the most pairs the map of everyone is drawn from
IN_PICTURES = (
    'select distinct f."assetId"::text as asset, f."personGroupId"::text as grp, a."localDateTime"::date as day '
    'from asset_face f join asset a on a.id = f."assetId" and a."deletedAt" is null '
    'and a.visibility in (\'timeline\', \'archive\') '
    'where f."personGroupId" = any(%(named)s::uuid[]) and f."deletedAt" is null and f."isVisible"')


def co_appearances(rows: list[dict], holder: dict[str, int], focus: int | None = None) -> list[dict]:
    """Pairs of people found in one picture, most pictures first. `rows`: (asset, face group, day);
    `holder`: face group -> person. A person with two faces counts once a picture. `focus`: only
    that person's pairs, with them as `a`."""
    pictures: dict = {}
    for r in rows:
        if r["grp"] in holder:
            pictures.setdefault(r["asset"], (r["day"], set()))[1].add(holder[r["grp"]])
    pairs: dict = {}
    for asset, (day, found) in sorted(pictures.items(), key=lambda p: (p[1][0], p[0]), reverse=True):
        if focus is None:
            ordered = sorted(found)
            here = [(a, b) for i, a in enumerate(ordered) for b in ordered[i + 1:]]
        else:
            here = [(focus, b) for b in found if b != focus] if focus in found else []
        for a, b in here:
            p = pairs.setdefault((a, b), {"a": a, "b": b, "photos": 0, "first": day, "last": day, "assets": []})
            p["photos"] += 1
            p["first"] = day  # newest first, so the last one seen is the earliest
            if len(p["assets"]) < SAMPLES:
                p["assets"].append({"asset": asset, "date": day.isoformat()})
    return sorted(pairs.values(), key=lambda p: (-p["photos"], -p["last"].toordinal(), p["a"], p["b"]))


def connections_of(conn, focus: int | None = None, limit: int = 100) -> dict:
    """Pairs with the two people named. `conn`: portal database. Hidden people are left out."""
    rows = conn.execute("select i.value as grp, p.id, p.name, p.is_self from person_identifiers i join people p on p.id = i.person_id "
                        "where i.kind = 'immich' and not p.hidden").fetchall()
    holder = {r["grp"]: r["id"] for r in rows}
    names = {r["id"]: r["name"] for r in rows}
    owner = {r["id"] for r in rows if r["is_self"]}
    if focus is not None and focus not in names:
        return {"available": True, "total": 0, "faces": {}, "pairs": []}
    immich = immich_connect()
    if immich is None:
        return {"available": False, "total": 0, "faces": {}, "pairs": []}
    query, args = IN_PICTURES, {"named": list(holder)}
    if focus is not None:  # only the pictures this person is in
        query += (' and f."assetId" in (select "assetId" from asset_face where "personGroupId" = any(%(mine)s::uuid[]) '
                  'and "deletedAt" is null and "isVisible")')
        args["mine"] = [g for g, p in holder.items() if p == focus]
    with immich:
        found = co_appearances(immich.execute(query, args).fetchall(), holder, focus)
    named = lambda i: {"id": i, "name": names[i], "is_self": i in owner}
    shown = found[:limit]
    # one face for each person on the list, to put beside their name
    on_list = {i for p in shown for i in (p["a"], p["b"])}
    tiles = face_tiles([g for g, i in holder.items() if i in on_list])
    faces: dict = {}
    for g, i in holder.items():
        if i in on_list and g in tiles:
            faces.setdefault(i, tiles[g])
    return {"available": True, "total": len(found), "faces": faces,
            "pairs": [{**p, "a": named(p["a"]), "b": named(p["b"])} for p in shown]}


# ---------- what to show about someone ----------
def fill_instagram(ids: list[dict], by_handle: dict, by_name: dict) -> None:
    mine = [i for i in ids if i["kind"] in ("ig_user", "ig_name")]
    shown_as = instagram_person([(i["kind"], i["value"], i["label"]) for i in mine], by_handle, by_name)
    for i, view in zip(mine, shown_as):
        i.update({key: view[key] for key in ("handle", "display", "inferred")})

def face_tiles(groups: list[str]) -> dict[str, dict]:
    """For each Immich face group, one face to cut out of a library photo (Immich's chosen one first)."""
    conn = immich_connect() if groups else None
    if conn is None:
        return {}
    with conn:
        rows = conn.execute(
            'select distinct on (f."personGroupId") f."personGroupId"::text as grp, f."assetId"::text as asset, '
            'f."imageWidth" as w, f."imageHeight" as h, f."boundingBoxX1" as x1, f."boundingBoxY1" as y1, '
            'f."boundingBoxX2" as x2, f."boundingBoxY2" as y2 from asset_face f '
            'join asset a on a.id = f."assetId" and a."deletedAt" is null and a.visibility in (\'timeline\', \'archive\') '
            'left join person p on p."faceAssetId" = f.id '
            'where f."personGroupId" = any(%s::uuid[]) and f."deletedAt" is null and f."isVisible" '
            'order by f."personGroupId", (p."faceAssetId" is not null) desc, '
            '(f."boundingBoxX2" - f."boundingBoxX1") desc', (groups,)).fetchall()
    return {r["grp"]: {"asset": r["asset"], "width": r["w"], "height": r["h"],
                       "box": [r["x1"], r["y1"], r["x2"], r["y2"]]} for r in rows}


def details(conn, people: list[int]) -> dict[int, dict]:
    """Everything that helps tell who a person is: identifiers, Instagram relations, a face, a last message."""
    out = {i: {"identifiers": [], "relations": [], "face": None, "latest": None} for i in people}
    owner: dict[Key, int] = {}
    for r in conn.execute("select person_id, kind, value, label, items, first_ts, last_ts from person_identifiers "
                          "where person_id = any(%s) order by items desc, kind, value", (people,)):
        pid = r.pop("person_id")
        out[pid]["identifiers"].append(r)
        owner[(r["kind"], r["value"])] = pid
    of = lambda kind: [v for k, v in owner if k == kind]
    maps = instagram_maps(conn)
    for entry in out.values():
        fill_instagram(entry["identifiers"], *maps)
    for r in conn.execute("select distinct lower(username) as u, relation from connections "
                          "where source = 'instagram' and lower(username) = any(%s) order by 2", (of("ig_user"),)):
        out[owner[("ig_user", r["u"])]]["relations"].append(r["relation"])

    def latest(kind: str, key: str, ts, text):
        entry = out[owner[(kind, key)]]
        if text and (entry["latest"] is None or ts > entry["latest"]["ts"]):
            entry["latest"] = {"ts": ts, "text": text}

    for r in conn.execute("select distinct on (contact) contact as k, ts, left(body, 160) as text from messages "
                          "where channel = 'instagram' and direction = 'in' and contact = any(%s) and body <> '' "
                          "order by contact, ts desc", (of("ig_name"),)):
        latest("ig_name", r["k"], r["ts"], r["text"])
    for kind in ("phone", "email"):
        for r in conn.execute("select distinct on (address) address as k, ts, left(body, 160) as text from messages "
                              "where channel <> 'instagram' and address = any(%s) and body <> '' "
                              "order by address, ts desc", (of(kind),)):
            latest(kind, r["k"], r["ts"], r["text"])
    groups = of("immich")
    for group, tile in face_tiles(groups).items():
        out[owner[("immich", group)]]["face"] = tile
    return out


# ---------- decisions ----------
def merge(conn, source: int, target: int) -> int:
    """Folds one person into another and returns the one that remains."""
    rows = {r["id"]: r for r in conn.execute(
        "select id, name, name_rank, is_self from people where id = any(%s) for update", ([source, target],))}
    if source == target or len(rows) != 2:
        raise LookupError("two different people are needed")
    if rows[source]["is_self"]:
        source, target = target, source
    a, b = rows[source], rows[target]
    if a["name_rank"] > b["name_rank"] and not b["is_self"]:
        conn.execute("update people set name=%s, name_rank=%s where id=%s", (a["name"], a["name_rank"], target))
    moved = [[r["kind"], r["value"]] for r in conn.execute(
        "update person_identifiers set person_id=%s where person_id=%s returning kind, value", (target, source))]
    conn.execute("insert into person_merges (name, name_rank, kept_name, kept_rank, identifiers) "
                 "values (%s, %s, %s, %s, %s::jsonb)",
                 (a["name"], a["name_rank"], b["name"], b["name_rank"], json.dumps(moved)))
    for r in conn.execute("select a, b, verdict from person_pairs where a=%s or b=%s", (source, source)).fetchall():
        other = r["b"] if r["a"] == source else r["a"]
        if other != target:
            conn.execute("insert into person_pairs (a, b, verdict) values (%s, %s, %s) on conflict (a, b) do update "
                         "set verdict = case when person_pairs.verdict = 'rejected' then 'rejected' "
                         "else excluded.verdict end", (min(other, target), max(other, target), r["verdict"]))
    conn.execute("insert into person_aliases (person_id, key, name) select %s, key, name from person_aliases "
                 "where person_id = %s on conflict do nothing", (target, source))
    repoint_rules(conn, source, target)
    conn.execute("delete from people where id=%s", (source,))
    apply_face_names(conn)
    return target


def repoint_rules(conn, source: int, target: int) -> None:
    """Decisions about names in messages (api/mentions.py) that named or were made with `source` now name `target`.
    Where `target` already has a decision for the same words and place, that one stays."""
    for r in conn.execute("select id, key, with_person, verdict, person_id from mention_rules "
                          "where with_person = %s or person_id = %s", (source, source)).fetchall():
        conn.execute("delete from mention_rules where id = %s", (r["id"],))
        with_person = target if r["with_person"] == source else r["with_person"]
        person = target if r["person_id"] == source else r["person_id"]
        if with_person == person and person is not None and r["verdict"] == "person" and r["with_person"] is not None:
            continue  # "Alex, said with Sam" cannot mean Sam
        conn.execute("insert into mention_rules (key, with_person, verdict, person_id) values (%s, %s, %s, %s) "
                     "on conflict (key, (coalesce(with_person, 0)), (coalesce(person_id, 0))) do nothing", (r["key"], with_person, r["verdict"], person))


def separate(conn, person: int, kind: str, value: str) -> int:
    """Moves one identifier out into a person of its own, and remembers they differ."""
    rows = conn.execute("select kind, value, label from person_identifiers where person_id=%s for update",
                        (person,)).fetchall()
    found = next((r for r in rows if (r["kind"], r["value"]) == (kind, value)), None)
    if not found or len(rows) < 2:
        raise LookupError("that person has no second identifier to separate")
    new = conn.execute("insert into people (name, name_rank) values (%s, 0) returning id",
                       (found["label"] or value,)).fetchone()["id"]
    conn.execute("update person_identifiers set person_id=%s where kind=%s and value=%s", (new, kind, value))
    forget(conn, [[kind, value]])
    conn.execute("insert into person_pairs (a, b, verdict) values (%s, %s, 'rejected')",
                 (min(person, new), max(person, new)))
    apply_face_names(conn)
    return new


def forget(conn, keys: list[list[str]]) -> None:
    """Identifiers that were separated again no longer belong to any merge in the history."""
    gone = {tuple(k) for k in keys}
    for r in conn.execute("select id, identifiers from person_merges where undone_at is null").fetchall():
        left = [k for k in r["identifiers"] if tuple(k) not in gone]
        if len(left) != len(r["identifiers"]):
            conn.execute("update person_merges set identifiers = %s::jsonb, "
                         "undone_at = case when %s then now() end where id = %s", (json.dumps(left), not left, r["id"]))


def undo(conn, merge_id: int) -> int:
    """Takes what one merge brought in back out, as a person of its own, and returns that person.
    Works by identifier, so it still applies if the combined person has been merged onward."""
    record = conn.execute("select * from person_merges where id=%s and undone_at is null for update",
                          (merge_id,)).fetchone()
    if not record:
        raise LookupError("that merge is already undone")
    keys = record["identifiers"]
    holders: dict = {}
    for kind, value in keys:
        row = conn.execute("select person_id from person_identifiers where kind=%s and value=%s for update",
                           (kind, value)).fetchone()
        if row:
            holders.setdefault(row["person_id"], []).append([kind, value])
    if not holders:
        raise LookupError("nothing from that merge is left to separate")
    for holder, theirs in holders.items():
        total = conn.execute("select count(*) as n from person_identifiers where person_id=%s", (holder,)).fetchone()["n"]
        if total == len(theirs):
            raise LookupError("that is all this person consists of now; there is nothing to separate it from")
    new = conn.execute("insert into people (name, name_rank) values (%s, %s) returning id",
                       (record["name"], record["name_rank"])).fetchone()["id"]
    for kind, value in keys:
        conn.execute("update person_identifiers set person_id=%s where kind=%s and value=%s", (new, kind, value))
    for holder in holders:
        # if the merge gave the other person this name, give back the one it had
        if record["kept_name"] and record["name_rank"] > record["kept_rank"]:
            conn.execute("update people set name=%s, name_rank=%s where id=%s and name=%s and name_rank=%s",
                         (record["kept_name"], record["kept_rank"], holder, record["name"], record["name_rank"]))
        conn.execute("insert into person_pairs (a, b, verdict) values (%s, %s, 'rejected') "
                     "on conflict (a, b) do update set verdict = 'rejected'", (min(holder, new), max(holder, new)))
    conn.execute("update person_merges set undone_at = now() where id=%s", (merge_id,))
    forget(conn, keys)
    apply_face_names(conn)
    return new


def use_default_name(conn, person: int) -> None:
    """Drops a typed name: the Immich one applies at once, another source's at the next refresh."""
    conn.execute("update people set name_rank = 0 where id=%s and not is_self", (person,))
    apply_face_names(conn)


def history_of_merges(conn, q: str = "", limit: int = 200) -> dict:
    """Merges that can still be undone, newest first."""
    holder = {(r["kind"], r["value"]): r for r in conn.execute(
        "select i.kind, i.value, i.label, p.id, p.name from person_identifiers i join people p on p.id = i.person_id")}
    maps = instagram_maps(conn)
    wanted = norm(q)
    found = []
    for r in conn.execute("select id, at, name, identifiers from person_merges where undone_at is null order by id desc"):
        held = [holder[tuple(k)] for k in r["identifiers"] if tuple(k) in holder]
        if not held:
            continue
        ids = [{"kind": h["kind"], "value": h["value"], "label": h["label"], "items": 0, "first_ts": None,
                "last_ts": None} for h in held]
        fill_instagram(ids, *maps)
        into = {"id": held[0]["id"], "name": held[0]["name"]}
        if wanted and wanted not in norm(" ".join([r["name"], into["name"]] + [f"{i['value']} {i['label'] or ''}" for i in ids])):
            continue
        found.append({"id": r["id"], "at": r["at"], "name": r["name"], "into": into, "identifiers": ids})
    return {"total": len(found), "merges": found[:limit]}


# ---------- routes ----------
LISTING = """
select p.id, p.name, p.is_self, p.hidden,
       coalesce(sum(i.items) filter (where i.kind in ('phone', 'ig_name', 'discord', 'linkedin')), 0)::bigint as messages,
       -- the same messages by where they happened; texts also holds calls (one number per phone number)
       coalesce(sum(i.items) filter (where i.kind = 'phone'), 0)::bigint as texts,
       coalesce(sum(i.items) filter (where i.kind = 'ig_name'), 0)::bigint as ig_dms,
       coalesce(sum(i.items) filter (where i.kind = 'discord'), 0)::bigint as discord_msgs,
       coalesce(sum(i.items) filter (where i.kind = 'email'), 0)::bigint as mails,
       coalesce(sum(i.items) filter (where i.kind = 'immich'), 0)::bigint as photos,
       max(i.last_ts) as last_ts,
       coalesce(sum(i.recent_30), 0)::bigint as r30,
       coalesce(sum(i.recent_90), 0)::bigint as r90,
       coalesce(sum(i.recent_365), 0)::bigint as r365,
       array_agg(distinct i.kind) filter (where i.kind is not null) as kinds,
       min(i.value) filter (where i.kind = 'immich') as face,
       array_agg(distinct i.label) filter (where i.label is not null) as labels,
       array_agg(i.value) filter (where i.kind = 'ig_user') as handles,
       jsonb_agg(jsonb_build_array(i.kind, i.value, i.label) order by i.items desc, i.value)
         filter (where i.kind in ('ig_user', 'ig_name')) as instagram,
       coalesce(string_agg(i.value, ' '), '') || ' ' || coalesce((select string_agg(distinct n.name, ' ') from person_names n
         join person_identifiers j on j.kind = n.kind and j.value = n.value where j.person_id = p.id), '')
         || ' ' || coalesce((select string_agg(a.name, ' ') from person_aliases a where a.person_id = p.id), '') as haystack
from people p left join person_identifiers i on i.person_id = p.id
group by p.id
"""

# messages that are with this person: their number, their one-to-one conversations, what they sent
THEIRS = ("((channel <> 'instagram' and address = any(%(addresses)s))"
          " or (channel = 'instagram' and direction = 'in' and contact = any(%(names)s))"
          " or (channel = 'instagram' and address = any(%(threads)s)))")


def brief(r: dict) -> dict:
    return {"id": r["id"], "name": r["name"], "is_self": r["is_self"], "hidden": r["hidden"],
            "messages": r["messages"], "texts": r["texts"], "ig_dms": r["ig_dms"], "discord_msgs": r["discord_msgs"],
            "mails": r["mails"], "photos": r["photos"], "last": r["last_ts"],
            "kinds": r["kinds"] or []}


REEL = "%/reel/%"


def reel_counts(conn) -> dict[int, list[int]]:
    """{person: [reels you sent them, reels they sent you]} from Instagram messages that carry a reel link.

    Received ones are counted by who sent them (also in group chats). Sent ones are counted only in
    conversations where one person is the only one who ever wrote to you, like THEIRS does.
    """
    owner = {r["value"]: r["person_id"] for r in conn.execute(
        "select value, person_id from person_identifiers where kind = 'ig_name'")}
    out: dict[int, list[int]] = {}
    for r in conn.execute("select contact, count(*) as n from messages where channel = 'instagram' and direction = 'in' "
                          "and body like %s group by contact", (REEL,)):
        if r["contact"] in owner:
            out.setdefault(owner[r["contact"]], [0, 0])[1] += r["n"]
    sole = {r["address"]: r["names"][0] for r in conn.execute(
        "select address, array_agg(distinct contact) as names from messages where channel = 'instagram' and direction = 'in' "
        "and address in (select address from messages where channel = 'instagram' and direction = 'out' and body like %s) "
        "group by address having count(distinct contact) = 1", (REEL,))}
    for r in conn.execute("select address, count(*) as n from messages where channel = 'instagram' and direction = 'out' "
                          "and body like %s group by address", (REEL,)):
        name = sole.get(r["address"])
        if name in owner:
            out.setdefault(owner[name], [0, 0])[0] += r["n"]
    return out


def weight(r: dict) -> int:
    return r["messages"] + 3 * r["mails"] + 5 * r["photos"]


# a source is a place someone is known from; both kinds of Instagram identifier are one
SOURCES = {"phone": "phone", "email": "email", "immich": "face", "ig_name": "instagram", "ig_user": "instagram",
           "discord": "discord", "linkedin": "linkedin"}
HAS = ("phone", "email", "instagram", "discord", "linkedin", "face", "messages", "mails")


def sources(r: dict) -> set[str]:
    return {SOURCES[k] for k in (r["kinds"] or []) if k in SOURCES}


def points(r: dict) -> int:
    return r["messages"] + r["mails"] + r["photos"]


def wanted_row(r: dict, min_sources: int, min_points: int, has: set[str]) -> bool:
    mine = sources(r) | {kind for kind in ("messages", "mails") if r[kind]}
    return len(sources(r)) >= min_sources and points(r) >= min_points and has <= mine


def arrange(rows: list[dict], order: str) -> list[dict]:
    """Largest first (names A to Z); ties go to the busier person."""
    keys = {"busiest": weight, "sources": lambda r: len(sources(r)), "points": points,
            "messages": lambda r: r["messages"], "texts": lambda r: r["texts"], "ig_dms": lambda r: r["ig_dms"],
            "discord_msgs": lambda r: r["discord_msgs"], "mails": lambda r: r["mails"], "photos": lambda r: r["photos"],
            "reels_sent": lambda r: r["reels_sent"], "reels_received": lambda r: r["reels_received"],
            "recent": lambda r: r["last_ts"].timestamp() if r["last_ts"] else float("-inf"),
            **{f"r{d}": (lambda r, k=f"r{d}": r[k]) for d in WINDOWS}}
    if order == "name":
        return sorted(rows, key=lambda r: (r["name"].casefold(), -weight(r)))
    return sorted(rows, key=lambda r: (order == "busiest" and not r["is_self"], -keys[order](r), -weight(r),
                                       r["name"].casefold()))


ORDERS = ("busiest", "sources", "points", "messages", "texts", "ig_dms", "discord_msgs", "mails", "photos", "recent", "reels_sent", "reels_received",
          *(f"r{d}" for d in WINDOWS), "name")


def values(ids: list[dict], kind: str) -> list[str]:
    return [i["value"] for i in ids if i["kind"] == kind]


def stats_of(ids: list[dict]) -> dict:
    """The numbers a profile header shows, from the identifiers (the same sums the directory row uses)."""
    total = lambda *kinds: sum(i["items"] for i in ids if i["kind"] in kinds)
    return {"lately": sum(i.get("recent_30") or 0 for i in ids), "texts": total("phone"), "instagram": total("ig_name"),
            "discord": total("discord"), "linkedin": total("linkedin"), "mails": total("email"), "photos": total("immich")}


CHANNELS = ("texts", "instagram", "discord", "linkedin", "mail")


def mail_others(row: tuple) -> set[str]:
    """The addresses a mail (as mail_rows gives it) was with, from the owner's side."""
    _, _, direction, sender, _, to, cc, _ = row
    return {sender or ""} if direction == "received" else {(a or "").lower() for a in (to or []) + (cc or [])}


def month_bars(rows: list[dict], mails: list[dt.datetime]) -> list[dict]:
    """[{month, n, by: {channel: count}}], oldest first. `rows`: (month, channel, n) from messages; `mails`: mail times."""
    zone = ZoneInfo(DEFAULT_TZ)
    by: dict[str, dict] = {}
    for r in rows:
        by.setdefault(r["month"], {})[r["channel"]] = r["n"]
    for ts in mails:
        month = ts.astimezone(zone).strftime("%Y-%m")
        by.setdefault(month, {})["mail"] = by.get(month, {}).get("mail", 0) + 1
    return [{"month": m, "n": sum(c.values()), "by": {k: c[k] for k in CHANNELS if k in c}} for m, c in sorted(by.items())]


def message_params(conn, ids: list[dict]) -> dict:
    names = values(ids, "ig_name")
    threads: list[str] = []
    if names:
        # conversations in which this person is the only one who ever wrote to the owner
        threads = [r["address"] for r in conn.execute(
            "select address from messages where channel = 'instagram' and address in "
            "(select address from messages where channel = 'instagram' and contact = any(%(n)s)) "
            "group by address having bool_and(contact = any(%(n)s))", {"n": names})]
    numbers = values(ids, "phone")
    dms = [f"dm:{v}" for v in values(ids, "discord")] + [f"li:{v}" for v in values(ids, "linkedin")]
    return {"addresses": numbers + values(ids, "email") + dms, "numbers": numbers, "names": names, "threads": threads}


def register(app, gold_db: str) -> None:
    import psycopg
    from fastapi import HTTPException, Request
    from psycopg.rows import dict_row
    from starlette.concurrency import run_in_threadpool

    state = {"running": False, "error": None, "tried": 0.0}
    guard = threading.Lock()

    def pg():
        return psycopg.connect(PG_DSN, row_factory=dict_row)

    def run_refresh() -> dict:
        try:
            with pg() as conn:
                result = refresh(conn, gold_db)
            state["error"] = None
            scan = getattr(app.state, "start_mention_scan", None)
            if scan:  # names in message bodies follow the people they name
                scan(False, MENTION_GAP)
            return result
        except Exception as exc:  # the message could quote a record: keep the type only
            state["error"] = type(exc).__name__
            print(f"people: refresh failed: {type(exc).__name__}", flush=True)
            raise
        finally:
            state["running"] = False

    def start_refresh(wait: bool) -> dict | None:
        with guard:
            if state["running"]:
                return None
            state["running"], state["tried"] = True, time.monotonic()
        if wait:
            return run_refresh()
        threading.Thread(target=run_refresh, daemon=True).start()
        return None

    @app.get("/api/people")
    def people_list(q: str = "", show: str = "active", limit: int = 200, sort: str = "busiest",
                    min_sources: int = 0, min_points: int = 0, has: str = "", reverse: bool = False):
        if show not in ("active", "all", "hidden"):
            raise HTTPException(400, "unknown list")
        needs = {h for h in has.split(",") if h}
        if sort not in ORDERS or not needs <= set(HAS):
            raise HTTPException(400, "unknown sort or filter")
        with pg() as conn:
            stamp = conn.execute("select refreshed from people_state").fetchone()
        if stamp is None:
            start_refresh(wait=True)
        elif (dt.datetime.now(dt.timezone.utc) - stamp["refreshed"]).total_seconds() > STALE_AFTER \
                and time.monotonic() - state["tried"] > STALE_AFTER:
            start_refresh(wait=False)
        with pg() as conn:
            rows = conn.execute(LISTING).fetchall()
            maps = instagram_maps(conn)
            reels = reel_counts(conn)
            stamp = conn.execute("select refreshed from people_state").fetchone()
        rows = [{**r, "reels_sent": reels.get(r["id"], [0, 0])[0], "reels_received": reels.get(r["id"], [0, 0])[1]} for r in rows]
        wanted = norm(q)
        found = []
        for r in rows:
            if (show == "hidden") != r["hidden"]:
                continue
            if wanted:
                if wanted not in norm(" ".join([r["name"], *(r["labels"] or []), r["haystack"] or ""])):
                    continue
            elif show == "active" and not (weight(r) or r["is_self"]):
                continue
            if wanted_row(r, min_sources, min_points, needs):
                found.append(r)
        found = arrange(found, sort)
        if reverse:
            found.reverse()
        tiles = face_tiles([r["face"] for r in found[:max(1, min(limit, 2000))] if r["face"]])
        listed = [{**brief(r), "face": tiles.get(r["face"]), "reels_sent": reels.get(r["id"], [0, 0])[0], "reels_received": reels.get(r["id"], [0, 0])[1], "sources": len(sources(r)), "points": points(r), "lately": {d: r[f"r{d}"] for d in WINDOWS}, "instagram": instagram_lines(instagram_person(r["instagram"] or [], *maps))}
                  for r in found[:max(1, min(limit, 2000))]]
        return {"total": len(found), "people": listed,
                "refreshed": stamp["refreshed"] if stamp else None, "refreshing": state["running"],
                "error": state["error"]}

    @app.post("/api/people/refresh")
    def people_refresh():
        result = start_refresh(wait=True)
        if result is None:
            raise HTTPException(409, "a refresh is already running")
        return result

    def candidates() -> tuple[dict, list[dict], set, set, dict]:
        with pg() as conn:
            rows = [r for r in conn.execute(LISTING).fetchall() if not r["hidden"] and not r["is_self"]]
            pairs = conn.execute("select a, b, verdict from person_pairs").fetchall()
            _, by_name = instagram_maps(conn)
            seen = facehints.pairs(conn)
        # a message sender whose display name exactly one account in the export carries
        account = {h: r["id"] for r in rows for h in (r["handles"] or [])}
        extra = dict(seen)
        for r in rows:
            for kind, value, _ in r["instagram"] or []:
                other = account.get(by_name.get(value)) if kind == "ig_name" else None
                if other and other != r["id"]:
                    extra[(min(other, r["id"]), max(other, r["id"]))] = (3.5, "that account has this display name")
        return ({r["id"]: r for r in rows},
                [{"id": r["id"], "names": [r["name"], *(r["labels"] or [])], "handles": r["handles"] or [],
                  "weight": weight(r)} for r in rows],
                {(p["a"], p["b"]) for p in pairs if p["verdict"] == "rejected"},
                {(p["a"], p["b"]) for p in pairs if p["verdict"] == "suggested"}, extra)

    def described(rows: list[dict]) -> dict[int, dict]:
        with pg() as conn:
            more = details(conn, [r["id"] for r in rows])
        return {r["id"]: {**brief(r), **more[r["id"]]} for r in rows}

    def shown(found: list[dict], by_id: dict) -> list[dict]:
        cards = described([by_id[i] for i in {i for s in found for i in (s["a"], s["b"])}])
        return [{"reason": s["reason"], "a": cards[s["a"]], "b": cards[s["b"]]} for s in found]

    @app.get("/api/people/suggestions")
    def suggestions():
        by_id, everyone, rejected, stored, extra = candidates()
        return shown(suggest(everyone, rejected, stored, extra=extra), by_id)

    @app.get("/api/people/{person_id}/matches")
    def matches(person_id: int):
        by_id, everyone, rejected, stored, extra = candidates()
        found = shown(suggest_for(person_id, everyone, rejected, stored, extra=extra), by_id)
        # the other person of each pair
        return [{"reason": s["reason"], "person": s["b"] if s["a"]["id"] == person_id else s["a"]} for s in found]

    @app.get("/api/people/connections")
    def connections_list():
        with pg() as conn:
            return connections_of(conn, limit=MAP_PAIRS)

    @app.get("/api/people/{person_id}/connections")
    def connections_for(person_id: int):
        with pg() as conn:
            ids_of(conn, person_id)
            return connections_of(conn, person_id, 60)

    @app.get("/api/people/merges")
    def merges(q: str = ""):
        with pg() as conn:
            return history_of_merges(conn, q)

    def ids_of(conn, person_id: int) -> tuple[dict, list[dict]]:
        person = conn.execute("select id, name, name_rank, is_self, hidden from people where id=%s",
                              (person_id,)).fetchone()
        if not person:
            raise HTTPException(404, "no such person")
        ids = conn.execute("select kind, value, label, items, first_ts, last_ts, recent_30 from person_identifiers "
                           "where person_id=%s order by items desc, kind, value", (person_id,)).fetchall()
        fill_instagram(ids, *instagram_maps(conn))
        return person, ids

    @app.get("/api/people/{person_id}")
    def profile(person_id: int):
        with pg() as conn:
            person, ids = ids_of(conn, person_id)
            months = []
            if not person["is_self"]:
                rows = conn.execute(
                    "select to_char(ts at time zone %(tz)s, 'YYYY-MM') as month, case when channel in "
                    "('instagram', 'discord', 'linkedin') then channel else 'texts' end as channel, count(*) as n "
                    f"from messages where {THEIRS} group by 1, 2", {**message_params(conn, ids), "tz": DEFAULT_TZ}).fetchall()
                addresses = set(values(ids, "email"))
                mails = [r[1] for r in mail_rows(conn, gold_db) if addresses & mail_others(r)] if addresses else []
                months = month_bars(rows, mails)
            aliases = aliases_of(conn.execute(
                "select n.source, n.name from person_names n join person_identifiers i on i.kind = n.kind and i.value = n.value "
                "where i.person_id = %s", (person_id,)).fetchall(), person["name"])
            typed = conn.execute("select name from person_aliases where person_id = %s", (person_id,)).fetchall()
            aliases = with_typed(aliases, typed, person["name"])
            connections = conn.execute(
                "select relation, username, min(since) as since from connections where source = 'instagram' and lower(username) = any(%s) "
                "group by 1, 2 order by 1", (values(ids, "ig_user"),)).fetchall()
        return {**person, "identifiers": ids, "months": months, "connections": connections,
                "aliases": aliases, "stats": stats_of(ids)}

    @app.get("/api/people/{person_id}/photos")
    def photos(person_id: int):
        """The library part of a profile, apart from it: Immich may be slow or away."""
        with pg() as conn:
            _, ids = ids_of(conn, person_id)
        shared = {"available": True, "total": 0, "photos": [], "places": [], "face": None}
        faces = values(ids, "immich")
        if faces:
            immich = immich_connect()
            if immich is None:
                shared["available"] = False
            else:
                tiles = face_tiles(faces)
                shared["face"] = next((tiles[g] for g in faces if g in tiles), None)  # the busiest face with a picture
                with immich:
                    found = ('from asset a where a."deletedAt" is null and a.visibility in (\'timeline\', \'archive\') '
                             'and a.id in (select "assetId" from asset_face where "personGroupId" = any(%s::uuid[]) '
                             'and "deletedAt" is null and "isVisible")')
                    shared["total"] = immich.execute(f"select count(*) as n {found}", (faces,)).fetchone()["n"]
                    shared["photos"] = [
                        {"asset": str(r["id"]), "date": r["day"].isoformat()} for r in immich.execute(
                            f'select a.id, a."localDateTime"::date as day {found} '
                            'order by a."localDateTime" desc limit 24', (faces,))]
                    shared["places"] = immich.execute(
                        "select concat_ws(', ', e.city, e.state, e.country) as place, count(*) as photos "
                        f'from (select a.id {found}) s join asset_exif e on e."assetId" = s.id '
                        "where e.city is not null group by 1 order by 2 desc limit 10", (faces,)).fetchall()
        return shared

    @app.get("/api/people/{person_id}/history")
    def history(person_id: int, before: dt.datetime | None = None, limit: int = 100, channel: str = ""):
        if channel not in ("", *CHANNELS, "calls"):
            raise HTTPException(400, "unknown channel")
        limit = max(1, min(limit, 200))
        until = before or dt.datetime(9999, 1, 1, tzinfo=dt.timezone.utc)
        if until.tzinfo is None:
            raise HTTPException(400, "before needs a time zone")
        with pg() as conn:
            person, ids = ids_of(conn, person_id)
            if person["is_self"]:
                return {"items": [], "next": None}
            params = {**message_params(conn, ids), "before": until, "limit": limit}
            only = {"texts": " and channel not in ('instagram', 'discord', 'linkedin')"}.get(channel, " and channel = %(channel)s")
            items = []
            if channel not in ("calls", "mail"):
                items = [{"ts": r["ts"], "kind": r["channel"], "direction": r["direction"], "who": r["contact"],
                          "text": r["body"]} for r in conn.execute(
                    "select ts, channel, direction, contact, left(body, 2000) as body from messages "
                    f"where ts < %(before)s and {THEIRS}{only if channel else ''} order by ts desc limit %(limit)s",
                    {**params, "channel": channel})]
            if channel in ("", "calls"):
                items += [{"ts": r["ts"], "kind": "call", "direction": r["direction"], "who": None,
                           "text": f"{r['duration_s'] // 60} min {r['duration_s'] % 60} s"} for r in conn.execute(
                    "select ts, direction, duration_s from calls where ts < %(before)s and address = any(%(numbers)s) "
                    "order by ts desc limit %(limit)s", params)]
            addresses = set(values(ids, "email")) if channel in ("", "mail") else set()
            mails = mail_rows(conn, gold_db) if addresses else []
        for _, ts, direction, sender, _, to, cc, subject in mails:
            others = {sender or ""} if direction == "received" else {(a or "").lower() for a in (to or []) + (cc or [])}
            if ts < until and addresses & others:
                items.append({"ts": ts, "kind": "email", "direction": "in" if direction == "received" else "out",
                              "who": None, "text": subject})
        items.sort(key=lambda i: i["ts"], reverse=True)
        items = items[:limit]
        return {"items": items, "next": items[-1]["ts"] if len(items) == limit else None}

    async def body(request: Request) -> dict:
        try:
            data = await request.json()
        except ValueError:
            raise HTTPException(400, "send JSON")
        if not isinstance(data, dict):
            raise HTTPException(400, "send a JSON object")
        return data

    def number(data: dict, key: str) -> int:
        if not isinstance(data.get(key), int):
            raise HTTPException(400, f"{key} is required")
        return data[key]

    def decide(action):
        try:
            with pg() as conn:
                return action(conn)
        except LookupError as exc:
            raise HTTPException(409, str(exc))
        except psycopg.errors.IntegrityError:
            raise HTTPException(409, "that no longer applies; reload the page")

    @app.post("/api/people/merge")
    async def merge_route(request: Request):
        data = await body(request)
        source, target = number(data, "source"), number(data, "target")
        return {"id": await run_in_threadpool(decide, lambda c: merge(c, source, target))}

    @app.post("/api/people/merges/{merge_id}/undo")
    def undo_route(merge_id: int):
        return {"id": decide(lambda c: undo(c, merge_id))}

    @app.post("/api/people/reject")
    async def reject(request: Request):
        data = await body(request)
        a, b = number(data, "a"), number(data, "b")
        await run_in_threadpool(decide, lambda c: c.execute(
            "insert into person_pairs (a, b, verdict) values (%s, %s, 'rejected') "
            "on conflict (a, b) do update set verdict = 'rejected'", (min(a, b), max(a, b))) and None)
        return {"ok": True}

    @app.post("/api/people/{person_id}/separate")
    async def separate_route(person_id: int, request: Request):
        data = await body(request)
        kind, value = str(data.get("kind")), str(data.get("value"))
        return {"id": await run_in_threadpool(decide, lambda c: separate(c, person_id, kind, value))}

    @app.post("/api/people/{person_id}/aliases")
    async def alias_add(person_id: int, request: Request):
        data = await body(request)
        await run_in_threadpool(decide, lambda c: add_alias(c, person_id, data.get("name")))
        return {"ok": True}

    @app.delete("/api/people/{person_id}/aliases")
    async def alias_remove(person_id: int, request: Request):
        data = await body(request)
        await run_in_threadpool(decide, lambda c: remove_alias(c, person_id, data.get("name")))
        return {"ok": True}

    @app.post("/api/people/{person_id}")
    async def change(person_id: int, request: Request):
        data = await body(request)

        def apply(conn):
            ids_of(conn, person_id)
            if "name" in data:
                name = " ".join(str(data["name"]).split()).replace("\x00", "")[:200]
                if not name:
                    raise HTTPException(400, "a name cannot be empty")
                conn.execute("update people set name=%s, name_rank=%s where id=%s", (name, RANK["manual"], person_id))
            if data.get("default_name"):
                use_default_name(conn, person_id)
            if "hidden" in data:
                conn.execute("update people set hidden=%s where id=%s and not is_self", (bool(data["hidden"]), person_id))

        await run_in_threadpool(decide, apply)
        return {"ok": True}
