"""Instagram "Download your information" (JSON) parser. Pure code, unit-testable.

Meta writes non-ASCII text as UTF-8 bytes escaped one by one, so every string is repaired.
Media files are not imported; they stay in the archive in bronze.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import zipfile
from collections.abc import Callable, Iterator

import parsers
import takeout

UTC = dt.timezone.utc


def fix(value):
    """Undo the byte-per-character escaping; leave text alone if it is not that."""
    if isinstance(value, str):
        try:
            return value.encode("latin-1").decode("utf-8")
        except UnicodeError:
            return value
    if isinstance(value, list):
        return [fix(v) for v in value]
    if isinstance(value, dict):
        return {fix(k): fix(v) for k, v in value.items()}
    return value


def when(seconds) -> dt.datetime | None:
    if not isinstance(seconds, (int, float)) or seconds <= 0:
        return None
    t = dt.datetime.fromtimestamp(seconds, UTC)
    return t if 2000 <= t.year <= 2100 else None


def records(stream, key: str | None) -> Iterator[dict]:
    """The records of a file that is either a list, or an object holding one under `key`."""
    for item in takeout.items(stream, f"{key}.item" if key else "item"):
        if isinstance(item, dict):
            yield fix(item)


# ---------- the label/value shape used by most newer files ----------
def labels(entries) -> dict:
    """{'URL': ..., 'Caption': ..., 'Owner.Username': ...} from a label_values list."""
    out: dict = {}

    def walk(node, prefix):
        for e in node or []:
            if not isinstance(e, dict):
                continue
            if "label" in e:
                value = e.get("value") or e.get("href") or e.get("timestamp_value")
                if value:
                    out.setdefault(prefix + e["label"], value)
            if "dict" in e:
                walk(e["dict"], f"{prefix}{e['title']}." if e.get("title") else prefix)

    walk(entries, "")
    return out


def entry(product: str, ts, title, url=None, detail=None):
    kind, row = takeout.activity("instagram " + product, ts, title, url, detail)
    return kind, {**row, "source": "instagram"}


def watched(product: str, verb: str) -> Callable:
    """Likes, saves, views: timestamp plus labelled URL / owner / caption."""
    def parse(stream, owner) -> Iterator[tuple[str, dict]]:
        for item in records(stream, None):
            ts = when(item.get("timestamp"))
            if not ts:
                continue
            v = labels(item.get("label_values"))
            who = v.get("Owner.Username") or v.get("Owner.Name")
            url = v.get("URL") or v.get("Website link you visited")
            title = v.get("Search query") or v.get("Website title") or v.get("Title of website page you visited")
            if verb:
                title = f"{verb} {who}" if who else verb
            yield entry(product, ts, title, url, v.get("Caption") or v.get("Title"))
    return parse


def listed(product: str, verb: str, key: str) -> Callable:
    """[{title: who, string_list_data: [{href, value, timestamp}]}]"""
    def parse(stream, owner):
        for item in records(stream, key):
            for d in item.get("string_list_data") or []:
                ts = when(d.get("timestamp"))
                if ts:
                    who = item.get("title") or d.get("value")
                    yield entry(product, ts, f"{verb} {who}" if who else verb, d.get("href"))
    return parse


def mapped(product: str, verb: str, key: str | None, text: str, who: str | None = None,
           time_key: str = "Time", extra: tuple = ()) -> Callable:
    """[{string_map_data: {Name: {value | timestamp}}}]"""
    def parse(stream, owner):
        for item in records(stream, key):
            data = item.get("string_map_data") or {}
            value = lambda name: (data.get(name) or {}).get("value") or (data.get(name) or {}).get("href")
            ts = when((data.get(time_key) or {}).get("timestamp"))
            if not ts:
                continue
            title = verb
            if who and value(who):
                title += f" {value(who)}"
            detail = " | ".join(x for x in [value(text)] + [value(n) for n in extra] if x)
            yield entry(product, ts, title, value("URL"), detail)
    return parse


def own_media(product: str, key: str | None) -> Callable:
    def parse(stream, owner):
        for item in records(stream, key):
            media = item.get("media") or [item]
            ts = when(item.get("creation_timestamp") or media[0].get("creation_timestamp"))
            if ts:
                caption = item.get("title") or media[0].get("title")
                yield entry(product, ts, caption or f"Posted a {product.split()[-1]}", None,
                            " ".join(m.get("uri", "") for m in media))
    return parse


# ---------- direct messages ----------
THREAD_RE = re.compile(r"messages/(?:inbox|message_requests)/([^/]+)/message_\d+\.json$")


def messages(thread: str) -> Callable:
    def parse(stream, owner):
        doc = fix(json.loads(stream.read()))
        people = [p.get("name") for p in doc.get("participants", [])]
        others = [p for p in people if p != owner]
        title = doc.get("title") or ", ".join(x for x in others if x) or thread
        for m in doc.get("messages", []):
            ms = m.get("timestamp_ms")
            ts = when(ms / 1000) if ms else None
            if not ts:
                continue
            sender = m.get("sender_name")
            direction = "other" if not owner else "out" if sender == owner else "in"
            parts = [m.get("content")]
            for key, noun in (("photos", "photo"), ("videos", "video"), ("audio_files", "voice message"),
                              ("files", "file")):
                if m.get(key):
                    parts.append(f"[{len(m[key])} {noun}]")
            if m.get("sticker"):
                parts.append("[sticker]")
            share = m.get("share") or {}
            parts += [share.get("link"), share.get("share_text")]
            body = takeout.clean("\n".join(p for p in parts if p))
            # incoming lines name the sender, outgoing ones the conversation
            contact = takeout.clean(sender if direction == "in" else title, 300)
            yield "message", {
                "ts": ts, "channel": "instagram", "direction": direction,
                "address": takeout.clean(thread, 300), "contact": contact, "body": body, "source": "instagram",
                "dedupe": parsers.dedupe_key("instagram", thread, ms, sender, body)}
    return parse


# ---------- people ----------
def connection(relation: str, username, name=None, url=None, since=None):
    username = takeout.clean(username, 200)
    return "connection", {"source": "instagram", "relation": relation, "username": username,
                          "name": takeout.clean(name, 300), "url": takeout.clean(url, 1000), "since": since,
                          "dedupe": parsers.dedupe_key("instagram", relation, username)}


def listed_people(relation: str, key: str | None) -> Callable:
    def parse(stream, owner):
        for item in records(stream, key):
            for d in item.get("string_list_data") or []:
                username = d.get("value") or item.get("title")
                if username:
                    yield connection(relation, username, None, d.get("href"), when(d.get("timestamp")))
    return parse


def labelled_people(relation: str) -> Callable:
    def parse(stream, owner):
        for item in records(stream, None):
            v = labels(item.get("label_values"))
            username = v.get("Username") or v.get("Name")
            if username:
                yield connection(relation, username, v.get("Name"), v.get("URL"), when(item.get("timestamp")))
    return parse


def synced_contacts(stream, owner):
    for item in records(stream, "contacts_contact_info"):
        data = item.get("string_map_data") or {}
        name = " ".join(x for x in ((data.get(k) or {}).get("value") for k in ("First Name", "Last Name")) if x)
        info = (data.get("Contact Information") or {}).get("value") or ""
        emails = [info.lower()] if "@" in info else []
        phones = [parsers.normalise_address(info)] if info and not emails else []
        if name or info:
            yield "contact", {"source": "instagram", "name": takeout.clean(name, 300), "emails": emails,
                              "phones": phones, "org": None, "birthday": None,
                              "dedupe": parsers.dedupe_key("instagram", name, info)}


HANDLERS: dict[str, Callable] = {
    "likes/liked_posts.json": watched("like", "Liked a post by"),
    "likes/liked_comments.json": listed("comment like", "Liked a comment by", "likes_comment_likes"),
    "saved/saved_posts.json": watched("saved", "Saved a post by"),
    "story_interactions/stories_viewed.json": watched("story view", "Viewed a story by"),
    "story_interactions/story_likes.json": watched("story like", "Liked a story by"),
    "ads_and_topics/posts_viewed.json": watched("post view", "Saw a post by"),
    "ads_and_topics/videos_watched.json": watched("video view", "Watched a video by"),
    "ads_and_topics/ads_viewed.json": watched("ad view", "Saw an ad from"),
    "link_history/link_history.json": watched("link", ""),
    "recent_searches/recent_searches.json": watched("search", ""),
    "recent_searches/profile_searches.json": listed("search", "Searched for", "searches_user"),
    "recent_searches/word_or_phrase_searches.json": mapped("search", "Searched", "searches_keyword", "Search"),
    "comments/post_comments_1.json": mapped("comment", "Commented on", None, "Comment", "Media Owner"),
    "comments/reels_comments.json": mapped("comment", "Commented on", "comments_reels_comments", "Comment", "Media Owner"),
    "login_and_profile_creation/login_activity.json": mapped(
        "login", "Signed in", "account_history_login_history", "IP Address", extra=("User Agent",)),
    "media/posts_1.json": own_media("own post", None),
    "media/stories.json": own_media("own story", "ig_stories"),
    "followers_and_following/followers_1.json": listed_people("follower", None),
    "followers_and_following/following.json": listed_people("following", "relationships_following"),
    "followers_and_following/close_friends.json": labelled_people("close friend"),
    "followers_and_following/profiles_you've_favorited.json": labelled_people("favourite"),
    "followers_and_following/pending_follow_requests.json": labelled_people("follow request pending"),
    "followers_and_following/recently_unfollowed_profiles.json": labelled_people("unfollowed"),
    "followers_and_following/restricted_profiles.json": labelled_people("restricted"),
    "contacts/synced_contacts.json": synced_contacts,
}


def handler_for(name: str) -> Callable | None:
    m = THREAD_RE.search(name)
    if m:
        return messages(m.group(1))
    parts = name.split("/")
    if "threads" in parts:  # Threads (the app) reuses some folder names
        return None
    tail = "/".join(parts[-2:])
    # long exports number their files: followers_2.json, post_comments_2.json, posts_2.json
    tail = re.sub(r"(followers|post_comments|posts)_\d+\.json$", r"\1_1.json", tail)
    return HANDLERS.get(tail)


# ---------- whose export ----------
FILE_RE = re.compile(r"(?:^|__)instagram-(.+?)-\d{4}-\d{2}-\d{2}-")


def owner(zf: zipfile.ZipFile, filename: str) -> tuple[str | None, str | None]:
    """(username, display name). The display name tells sent messages from received ones."""
    username = display = None
    for name in zf.namelist():
        if name.endswith("personal_information/personal_information.json"):
            for item in fix(json.loads(zf.read(name))).get("profile_user", []):
                data = item.get("string_map_data") or {}
                username = (data.get("Username") or {}).get("value")
                display = (data.get("Name") or {}).get("value")
    if not username:
        m = FILE_RE.search(filename)
        username = m.group(1) if m else None
    if not display:  # a part without the profile: the one person present in most conversations
        seen: dict[str, int] = {}
        threads: dict[str, str] = {}
        for name in zf.namelist():
            m = THREAD_RE.search(name)
            if m:
                threads.setdefault(m.group(1), name)
        for name in list(threads.values())[:50]:
            for p in fix(json.loads(zf.read(name))).get("participants", []):
                seen[p.get("name")] = seen.get(p.get("name"), 0) + 1
        if len(threads) >= 3 and seen:
            best = max(seen, key=seen.get)
            if seen[best] >= 0.8 * min(len(threads), 50):
                display = best
    return parsers.normalise_account(username), display


def group(name: str) -> str:
    parts = [p for p in name.split("/") if p]
    return "/".join(parts[:2]) if len(parts) > 2 else (parts[0] if parts else name)
