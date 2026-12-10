"""Discord "Request all of my Data" package. Pure code, unit-testable.

What a package holds, and what is done with it:
  Messages/c<id>/messages.json   only what the owner wrote (never the other side)  -> messages
  Messages/index.json, channel.json, Servers/*/channels.json                         -> discord_channels (who a DM is with)
  Account/user.json              friends list                                        -> connections
                                 per-game totals                                     -> activity
  Servers/*/audit-log.json       the owner's actions in a server                     -> activity
  Support_Tickets/tickets.json                                                       -> activity
  Activity/*/events-*.json       ~5 GB of client telemetry, read line by line; kept: -> activity
                                 sessions, games played (heartbeats), voice calls
Left out on purpose and named in the import note: billing and payment sources, IP addresses, e-mail and phone
numbers, session ids, settings, ad profiles and quests. The package stays in bronze, so any of it can be added later.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import re
import zipfile
from collections import Counter
from collections.abc import Callable, Iterator

import parsers
import takeout

UTC = dt.timezone.utc
EPOCH_MS = 1420070400000  # Discord snowflakes count milliseconds from 2015-01-01

MESSAGES_RE = re.compile(r"(?:^|/)[Mm]essages/c?(\d+)/messages\.(json|csv)$")
CHANNEL_JSON_RE = re.compile(r"(?:^|/)[Mm]essages/c?(\d+)/channel\.json$")
INDEX_RE = re.compile(r"(?:^|/)[Mm]essages/index\.json$")
USER_RE = re.compile(r"(?:^|/)Account/user\.json$")
GUILD_FILE_RE = re.compile(r"(?:^|/)Servers/(\d+)/(guild|channels|audit-log)\.json$")
SERVERS_INDEX_RE = re.compile(r"(?:^|/)Servers/index\.json$")
TICKETS_RE = re.compile(r"(?:^|/)Support_Tickets/tickets\.json$")
EVENTS_RE = re.compile(r"(?:^|/)Activity/[^/]+/events-[^/]*\.json$")

DM_NAME = re.compile(r"^Direct Message with (.+)$")
# numeric channel types in Servers/*/channels.json
CHANNEL_TYPES = {0: "GUILD_TEXT", 1: "DM", 2: "GUILD_VOICE", 3: "GROUP_DM", 4: "GUILD_CATEGORY", 5: "GUILD_ANNOUNCEMENT",
                 10: "ANNOUNCEMENT_THREAD", 11: "PUBLIC_THREAD", 12: "PRIVATE_THREAD", 13: "STAGE_VOICE",
                 15: "GUILD_FORUM", 16: "GUILD_MEDIA"}
NOT_IMPORTED = ("billing and payment sources, IP addresses, e-mail and phone numbers, settings, ad profile and quests "
                "(kept in the archive)")


def snowflake_time(value) -> dt.datetime | None:
    try:
        ms = (int(value) >> 22) + EPOCH_MS
    except (TypeError, ValueError):
        return None
    t = dt.datetime.fromtimestamp(ms / 1000, UTC)
    return t if 2015 <= t.year <= 2100 else None


def when(value) -> dt.datetime | None:
    """A timestamp the package wrote: "2026-12-03 22:45:17", ISO with an offset, or JSON-quoted ISO. UTC unless told."""
    if not isinstance(value, str):
        return None
    text = value.strip().strip('"')
    if not text:
        return None
    try:
        t = parsers.parse_time(text.replace(" ", "T", 1) if " " in text and "T" not in text else text)
    except ValueError:
        return None
    return t if takeout.plausible(t) else None


def read_json(zf: zipfile.ZipFile, name: str):
    with zf.open(name) as fh:
        return json.load(fh)


# ---------- the package as a whole ----------
class Package:
    """What every file needs to know about the others: who the owner is, who each DM is with, what a channel is called."""

    def __init__(self, zf: zipfile.ZipFile):
        self.zf = zf
        names = [i.filename for i in zf.infolist() if not i.is_dir()]
        self.names = names
        self.user_id: str | None = None
        self.username: str | None = None
        self.friends: dict[str, dict] = {}  # id -> {username, name, type}
        user_file = next((n for n in names if USER_RE.search(n)), None)
        self.user = read_json(zf, user_file) if user_file else {}
        self.user_id = str(self.user.get("id")) if self.user.get("id") else None
        self.username = parsers.normalise_account(self.user.get("username"))
        for r in self.user.get("relationships") or []:
            u = r.get("user") or {}
            if r.get("id"):
                self.friends[str(r["id"])] = {"username": u.get("username"), "name": u.get("global_name") or u.get("username"),
                                              "type": r.get("type")}
        index_file = next((n for n in names if INDEX_RE.search(n)), None)
        self.index: dict[str, str | None] = read_json(zf, index_file) if index_file else {}
        servers_file = next((n for n in names if SERVERS_INDEX_RE.search(n)), None)
        self.servers: dict[str, str] = read_json(zf, servers_file) if servers_file else {}
        self.guild_channels: dict[str, tuple[str, str, str]] = {}  # channel id -> (guild id, name, type)
        for n in names:
            m = GUILD_FILE_RE.search(n)
            if m and m.group(2) == "channels":
                for c in read_json(zf, n) or []:
                    if isinstance(c, dict) and c.get("id"):
                        self.guild_channels[str(c["id"])] = (m.group(1), c.get("name") or "", CHANNEL_TYPES.get(c.get("type"), str(c.get("type"))))
        self.channels: dict[str, dict] = {}
        for n in names:
            m = CHANNEL_JSON_RE.search(n)
            if m:
                try:
                    self.channels[m.group(1)] = read_json(zf, n)
                except ValueError:
                    continue

    # -- naming --
    def person_label(self, user_id: str, fallback: str | None = None) -> str:
        f = self.friends.get(user_id)
        return (f and f["name"]) or fallback or user_id

    def channel_info(self, cid: str) -> dict:
        """{type, label, other_id, other_name, guild_id, guild_name} for one channel."""
        meta = self.channels.get(cid, {})
        kind = meta.get("type") or "UNKNOWN"
        title = self.index.get(cid)
        info = {"id": cid, "type": kind, "name": None, "guild_id": None, "guild_name": None, "other_id": None, "other_name": None}
        recipients = [str(r) for r in meta.get("recipients") or []]
        if kind == "DM":
            others = [r for r in recipients if r != self.user_id]
            m = DM_NAME.match(title or "")
            info["other_id"] = others[0] if others else None
            info["other_name"] = self.person_label(info["other_id"], m.group(1) if m else None) if info["other_id"] else (m.group(1) if m else None)
            info["name"] = info["other_name"]
        elif kind == "GROUP_DM":
            names = [self.person_label(r) for r in recipients if r != self.user_id]
            info["name"] = meta.get("name") or title or (", ".join(names[:5]) + (f" +{len(names) - 5}" if len(names) > 5 else "") or "group chat")
        else:
            guild_id, name, _ = self.guild_channels.get(cid, (None, "", ""))
            guild = (meta.get("guild") or {}).get("id") or guild_id
            if guild:
                info["guild_id"] = str(guild)
                info["guild_name"] = self.servers.get(str(guild)) or (meta.get("guild") or {}).get("name")
            channel_name = meta.get("name") or name
            if not info["guild_name"] and title and "," in title:  # "Unknown channel, Server name"
                info["guild_name"] = title.split(",", 1)[1].strip() or None
            info["name"] = channel_name or (title if title and not title.startswith("Unknown channel") else None)
        return info

    def label(self, cid: str) -> str:
        i = self.channel_info(cid)
        if i["type"] in ("DM", "GROUP_DM"):
            return i["name"] or "unknown"
        parts = [p for p in (i["guild_name"], f"#{i['name']}" if i["name"] else "unknown channel") if p]
        return " / ".join(parts)


# ---------- rows ----------
def attachment_note(raw) -> str | None:
    """The package lists attachments as links (usually expired); keep only how many and their file names."""
    if not raw or not isinstance(raw, str):
        return None
    urls = [u for u in raw.split() if u]
    if not urls:
        return None
    names = [takeout.clean(u.split("?")[0].rsplit("/", 1)[-1], 80) for u in urls[:5]]
    more = f" +{len(urls) - 5}" if len(urls) > 5 else ""
    return f"[{len(urls)} attachment{'s' if len(urls) != 1 else ''}: {', '.join(n for n in names if n)}{more}]"


def message_rows(pkg: Package, cid: str, items: Iterator[dict]) -> Iterator[tuple[str, dict]]:
    info = pkg.channel_info(cid)
    dm = info["type"] == "DM" and info["other_id"]
    address = f"dm:{info['other_id']}" if dm else cid
    contact = takeout.clean(pkg.label(cid), 300)
    yield "discord_channel", {**info, "name": takeout.clean(info["name"], 300), "guild_name": takeout.clean(info["guild_name"], 300),
                              "other_name": takeout.clean(info["other_name"], 300)}
    for m in items:
        ts = when(m.get("Timestamp"))
        mid = m.get("ID")
        if ts is None or mid is None:
            continue
        body = takeout.clean("\n".join(p for p in (m.get("Contents"), attachment_note(m.get("Attachments"))) if p), 20000)
        if not body:
            continue
        yield "message", {"ts": ts, "channel": "discord", "direction": "out", "address": address, "contact": contact,
                          "body": body, "source": "discord", "dedupe": parsers.dedupe_key("discord", cid, mid)}


def messages_unit(pkg: Package, member: str, cid: str, ext: str) -> Callable:
    def parse():
        with pkg.zf.open(member) as fh:
            if ext == "json":
                data = json.load(fh)
                items = (m for m in data if isinstance(m, dict))
            else:
                items = csv.DictReader(io.TextIOWrapper(fh, encoding="utf-8", newline=""))
            yield from message_rows(pkg, cid, items)
    return parse


def channel_rows(pkg: Package) -> Iterator[tuple[str, dict]]:
    """Servers' channels and the channels of messages; one row per channel id."""
    seen: set[str] = set()
    for cid in pkg.channels:
        seen.add(cid)
        yield "discord_channel", {**pkg.channel_info(cid)}
    for cid, (guild, name, kind) in pkg.guild_channels.items():
        if cid in seen:
            continue
        yield "discord_channel", {"id": cid, "type": kind, "name": takeout.clean(name, 300), "guild_id": guild,
                                  "guild_name": takeout.clean(pkg.servers.get(guild), 300), "other_id": None, "other_name": None}


def friend_rows(pkg: Package) -> Iterator[tuple[str, dict]]:
    for uid, f in pkg.friends.items():
        relation = {"FRIEND": "friend", "PENDING_OUTGOING": "request sent", "PENDING_INCOMING": "request received",
                    "BLOCKED": "blocked"}.get(str(f["type"]), str(f["type"]).lower())
        username = takeout.clean(f["username"], 200) or uid
        yield "connection", {"source": "discord", "relation": relation, "username": username, "name": takeout.clean(f["name"], 300),
                             "url": f"https://discord.com/users/{uid}", "since": None,
                             "dedupe": parsers.dedupe_key("discord", relation, uid)}


def application_rows(pkg: Package, names: dict[str, str]) -> Iterator[tuple[str, dict]]:
    """Total time per game, as the account records it (names come from the games seen in the events)."""
    for s in pkg.user.get("user_activity_application_statistics") or []:
        ts = when(s.get("last_played_at"))
        seconds = s.get("total_duration")
        if ts is None or not isinstance(seconds, (int, float)):
            continue
        app = str(s.get("application_id"))
        title = names.get(app) or f"application {app}"
        yield takeout.activity("discord game total", ts, title, None, f"{round(seconds / 60):,} min in all, last played {ts.date()}")


def audit_rows(pkg: Package, member: str, guild: str) -> Iterator[tuple[str, dict]]:
    data = read_json(pkg.zf, member)
    for e in data if isinstance(data, list) else []:
        if not isinstance(e, dict):
            continue
        ts = when(e.get("created_at") or e.get("timestamp")) or snowflake_time(e.get("id"))
        if ts is None:
            continue
        yield takeout.activity("discord server action", ts, f"{pkg.servers.get(guild) or guild}: {e.get('action_type') or e.get('event_type') or 'action'}",
                               None, json.dumps({k: v for k, v in e.items() if k in ("action_type", "target_id", "reason", "changes")})[:2000])


def ticket_rows(pkg: Package, member: str) -> Iterator[tuple[str, dict]]:
    data = read_json(pkg.zf, member)
    for t in data if isinstance(data, list) else []:
        if not isinstance(t, dict):
            continue
        ts = when(t.get("created_at") or t.get("createdAt")) or snowflake_time(t.get("id"))
        if ts is None:
            continue
        yield takeout.activity("discord support ticket", ts, t.get("subject") or t.get("title") or "support ticket", None,
                               takeout.clean(t.get("description") or t.get("status"), 2000))


# ---------- the telemetry ----------
KEEP = re.compile(rb'"event_type"\s*:\s*"(session_start|session_end|running_game_heartbeat|leave_voice_channel)"')
TYPE = re.compile(rb'"event_type"\s*:\s*"([a-z_0-9]+)"')


def seconds(a: dt.datetime, b: dt.datetime) -> int:
    return max(0, int((b - a).total_seconds()))


def event_rows(pkg: Package, member: str, apps: dict[str, str], skipped: Counter) -> Iterator[tuple[str, dict]]:
    """Sessions, games and voice calls out of one telemetry file. Everything else is counted, not kept."""
    sessions: dict[str, list] = {}  # session -> [start, end]
    games: dict[tuple, list] = {}  # (heartbeat session, game) -> [first, last, beats]
    with pkg.zf.open(member) as fh:
        for line in fh:
            m = KEEP.search(line)
            if not m:
                t = TYPE.search(line)
                skipped[t.group(1).decode() if t else "other"] += 1
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            ts = when(e.get("timestamp"))
            if ts is None:
                continue
            kind = e["event_type"]
            if kind in ("session_start", "session_end") and e.get("session"):
                s = sessions.setdefault(e["session"], [None, None])
                s[0 if kind == "session_start" else 1] = ts
            elif kind == "running_game_heartbeat" and e.get("game_name"):
                if e.get("game_id"):
                    apps[str(e["game_id"])] = e["game_name"]
                g = games.setdefault((e.get("client_heartbeat_session_id") or "", e["game_name"]), [ts, ts, 0])
                g[0], g[1], g[2] = min(g[0], ts), max(g[1], ts), g[2] + 1
            elif kind == "leave_voice_channel":
                try:
                    duration = int(e.get("duration"))
                except (TypeError, ValueError):
                    continue
                cid = e.get("channel_id")
                title = pkg.label(str(cid)) if cid and str(cid) in pkg.channels or str(cid) in pkg.guild_channels else (
                    pkg.servers.get(str(e.get("guild_id"))) or "voice call")
                yield takeout.activity("discord voice", ts - dt.timedelta(seconds=duration), title, None, f"{round(duration / 60):,} min")
    for start, end in sessions.values():
        if start is not None:
            yield takeout.activity("discord session", start, "Discord session", None,
                                   f"{round(seconds(start, end) / 60):,} min" if end else None)
    for (_, game), (first, last, beats) in games.items():
        yield takeout.activity("discord game", first, game, None, f"{beats} heartbeats over {round(seconds(first, last) / 60):,} min")


# ---------- the whole package ----------
def owner(zf: zipfile.ZipFile) -> str | None:
    """The account's username, which separates two packages of different people."""
    for n in zf.namelist():
        if USER_RE.search(n):
            return parsers.normalise_account(read_json(zf, n).get("username"))
    return None


def export(path, name) -> Iterator[tuple[str | None, object]]:
    """(label, parse) per unit of work, then (None, closing remark). Same contract as run.py's other archive walkers."""
    with zipfile.ZipFile(path) as zf:
        pkg = Package(zf)
        if not pkg.user_id:
            raise ValueError("this does not look like a Discord data package (no Account/user.json)")
        yield "Account/user.json", lambda: friend_rows(pkg)
        yield "channels", lambda: channel_rows(pkg)
        apps: dict[str, str] = {}
        skipped: Counter = Counter()
        events = []
        for member in pkg.names:
            if (m := MESSAGES_RE.search(member)):
                yield member, messages_unit(pkg, member, m.group(1), m.group(2))
            elif (m := GUILD_FILE_RE.search(member)) and m.group(2) == "audit-log":
                yield member, (lambda member=member, g=m.group(1): audit_rows(pkg, member, g))
            elif TICKETS_RE.search(member):
                yield member, (lambda member=member: ticket_rows(pkg, member))
            elif EVENTS_RE.search(member):
                events.append(member)
        for member in events:
            yield member, (lambda member=member: event_rows(pkg, member, apps, skipped))
        yield "Account/user.json game totals", lambda: application_rows(pkg, apps)
        top = skipped.most_common(8)
        text = ", ".join(f"{k} ({v:,})" for k, v in top) + (", ..." if len(skipped) > 8 else "")
        yield None, f"not imported: {NOT_IMPORTED}; telemetry events left out: {text or 'none'}"
