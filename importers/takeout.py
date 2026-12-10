"""Google Takeout parsers. Pure code (no database), so everything here is unit-testable.

Archives (.zip or .tgz) are read member by member without extracting them. Each handler
takes a binary stream and yields (kind, row) pairs, like the parsers in parsers.py.
Google Photos is deliberately ignored: Immich is the photo authority.
"""
from __future__ import annotations

import codecs
import csv
import datetime as dt
import email
import email.parser
import email.policy
import hashlib
import io
import json
import posixpath
import re
import tarfile
import zipfile
import zoneinfo
from collections.abc import Callable, Iterator
from email.utils import getaddresses, parsedate_to_datetime
from html.parser import HTMLParser
from xml.etree import ElementTree

import parsers

try:
    import ijson  # streams large JSON; the stdlib fallback loads the whole member
except ImportError:  # pragma: no cover
    ijson = None

UTC = dt.timezone.utc
CHUNK = 1 << 20
MAX_MESSAGE = 30 << 20  # bytes of one mail message kept in memory; the rest (attachments) is cut
MAX_TEXT = 100_000


def clean(value, limit: int = MAX_TEXT) -> str | None:
    """Postgres text cannot hold NUL or lone surrogates."""
    if value is None:
        return None
    s = str(value).encode("utf-8", "replace").decode("utf-8").replace("\x00", "").strip()
    return s[:limit] or None


def chunks(stream) -> Iterator[bytes]:
    while True:
        block = stream.read(CHUNK)
        if not block:
            return
        yield block


def lines(stream) -> Iterator[bytes]:
    """Lines of a binary stream (zip and tar members do not all support readline well)."""
    held = b""
    for block in chunks(stream):
        parts = (held + block).split(b"\n")
        held = parts.pop()
        for p in parts:
            yield p + b"\n"
        if len(held) > MAX_MESSAGE:  # a "line" this long is not text; do not grow without bound
            yield held
            held = b""
    if held:
        yield held


def items(stream, prefix: str) -> Iterator[dict]:
    """Objects of the array at `prefix` ('item' = top-level array, 'a.item' = doc['a'])."""
    if ijson is not None:
        yield from ijson.items(stream, prefix, use_float=True)
        return
    doc = json.loads(stream.read())
    for key in prefix.split(".")[:-1]:
        doc = doc.get(key, []) if isinstance(doc, dict) else []
    yield from (doc if isinstance(doc, list) else [])


def activity(product: str, ts: dt.datetime, title, url=None, detail=None) -> tuple[str, dict]:
    title, url, detail = clean(title, 2000), clean(url, 4000), clean(detail, 20000)
    # to the second, so the JSON and HTML exports of one history count each event once
    key = parsers.dedupe_key("activity", product, int(ts.timestamp()), url or title)
    return "activity", {"ts": ts, "product": product, "title": title, "url": url, "detail": detail, "dedupe": key}


def plausible(ts: dt.datetime) -> bool:
    return 1990 <= ts.year <= 2100


# ---------- Chrome ----------
def chrome_history(stream, name: str) -> Iterator[tuple[str, dict]]:
    for e in items(stream, "Browser History.item"):
        usec = e.get("time_usec")
        if not usec:
            continue
        ts = dt.datetime.fromtimestamp(int(usec) / 1e6, UTC)
        if plausible(ts):
            yield activity("chrome", ts, e.get("title"), e.get("url"), e.get("page_transition"))


# ---------- My Activity and YouTube history ----------
def _product(name: str) -> str:
    parts = name.split("/")
    if "My Activity" in parts[:-2]:
        return parts[parts.index("My Activity") + 1].lower()
    return "youtube"


def activity_json(stream, name: str) -> Iterator[tuple[str, dict]]:
    product = _product(name)
    for e in items(stream, "item"):
        if not isinstance(e, dict) or not e.get("time"):
            continue
        ts = parsers.parse_time(e["time"])
        if not plausible(ts):
            continue
        extra = [s.get("name") for s in e.get("subtitles") or [] if isinstance(s, dict)]
        extra += [d.get("name") for d in e.get("details") or [] if isinstance(d, dict)]
        yield activity(product, ts, e.get("title"), e.get("titleUrl"), " | ".join(x for x in extra if x))


ZONES = {"UTC": 0, "GMT": 0, "EST": -5, "EDT": -4, "CST": -6, "CDT": -5, "MST": -7, "MDT": -6,
         "PST": -8, "PDT": -7, "AKST": -9, "AKDT": -8, "HST": -10, "AST": -4, "BST": 1, "WET": 0,
         "WEST": 1, "CET": 1, "CEST": 2, "EET": 2, "EEST": 3, "IST": 5.5, "HKT": 8, "SGT": 8,
         "JST": 9, "KST": 9, "AEST": 10, "AEDT": 11, "NZST": 12, "NZDT": 13}
MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
DATE_RE = re.compile(
    r"^([A-Z][a-z]{2,8})\.? (\d{1,2}), (\d{4}),? (\d{1,2}):(\d\d):(\d\d) ?([AP]M)? ([A-Z]{2,5}(?:[+-]\d{1,2}(?::\d\d)?)?)$")


def activity_date(text: str) -> dt.datetime | None:
    """'Dec 3, 2026, 5:00:00 PM EST' as Takeout's HTML writes it (English exports)."""
    m = DATE_RE.match(" ".join(text.split()))
    if not m:
        return None
    month = MONTHS.get(m.group(1)[:3].lower())
    zone = m.group(8)
    offset = ZONES.get(zone)
    if offset is None:
        z = re.match(r"^(?:GMT|UTC)([+-])(\d{1,2})(?::(\d\d))?$", zone)
        if z:
            offset = (1 if z.group(1) == "+" else -1) * (int(z.group(2)) + int(z.group(3) or 0) / 60)
    if month is None or offset is None:
        return None
    hour = int(m.group(4))
    if m.group(7):
        hour = hour % 12 + (12 if m.group(7) == "PM" else 0)
    try:
        return dt.datetime(int(m.group(3)), month, int(m.group(2)), hour, int(m.group(5)), int(m.group(6)),
                           tzinfo=dt.timezone(dt.timedelta(hours=offset)))
    except ValueError:
        return None


class _Activity(HTMLParser):
    """Collects the text lines and first link of each activity cell."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0  # div depth inside the body cell, 0 = outside
        self.segments: list[str] = [""]
        self.url: str | None = None
        self.done: list[tuple[list[str], str | None]] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "div":
            if self.depth:
                self.depth += 1
            else:
                cls = (a.get("class") or "").split()
                if "content-cell" in cls and "mdl-typography--body-1" in cls and "mdl-typography--text-right" not in cls:
                    self.depth, self.segments, self.url = 1, [""], None
        elif self.depth and tag == "br":
            self.segments.append("")
        elif self.depth and tag == "a" and self.url is None:
            self.url = a.get("href")

    def handle_endtag(self, tag):
        if tag == "div" and self.depth:
            self.depth -= 1
            if not self.depth:
                self.done.append(([s for s in (" ".join(x.split()) for x in self.segments) if s], self.url))

    def handle_data(self, data):
        if self.depth:
            self.segments[-1] += data


def activity_html(stream, name: str) -> Iterator[tuple[str, dict]]:
    product = _product(name)
    parser, decoder = _Activity(), codecs.getincrementaldecoder("utf-8")("replace")
    cells = parsed = 0

    def drain():
        nonlocal cells, parsed
        for segments, url in parser.done:
            cells += 1
            for i in range(len(segments) - 1, -1, -1):
                ts = activity_date(segments[i])
                if ts:
                    if plausible(ts) and i:
                        parsed += 1
                        yield activity(product, ts.astimezone(UTC), segments[0], url, " | ".join(segments[1:i]))
                    break
        parser.done.clear()

    for block in chunks(stream):
        parser.feed(decoder.decode(block))
        yield from drain()
    parser.close()
    yield from drain()
    if cells and not parsed:
        raise ValueError(f"{cells} entries but no readable date (non-English export? choose JSON in Takeout)")
    if cells > parsed:
        yield "skipped", {"what": "activity entries without a readable date", "count": cells - parsed}


# ---------- Location ----------
def location_records(stream, name: str) -> Iterator[tuple[str, dict]]:
    batch = []
    for loc in items(stream, "locations.item"):
        batch.append(loc)
        if len(batch) >= 5000:
            yield from parsers.google_timeline({"locations": batch})
            batch = []
    yield from parsers.google_timeline({"locations": batch})


def _e7(d: dict | None) -> tuple[float, float] | None:
    if not d:
        return None
    lat = d.get("latitudeE7", d.get("latE7"))
    lon = d.get("longitudeE7", d.get("lngE7"))
    if lat is None or lon is None:
        return None
    ll = (lat / 1e7, lon / 1e7)
    return ll if parsers.valid(*ll) else None


def semantic_history(stream, name: str) -> Iterator[tuple[str, dict]]:
    for obj in items(stream, "timelineObjects.item"):
        visit = obj.get("placeVisit")
        if visit:
            loc, span = visit.get("location", {}), visit.get("duration", {})
            ll = _e7(loc)
            if span.get("startTimestamp") and span.get("endTimestamp"):
                yield "visit", {
                    "start_ts": parsers.parse_time(span["startTimestamp"]),
                    "end_ts": parsers.parse_time(span["endTimestamp"]),
                    "lat": ll[0] if ll else None, "lon": ll[1] if ll else None,
                    "place_id": loc.get("placeId"), "label": clean(loc.get("name") or loc.get("address"), 300)}
        move = obj.get("activitySegment")
        if move:
            for p in (move.get("simplifiedRawPath") or {}).get("points", []):
                ll = _e7(p)
                if ll and p.get("timestamp"):
                    yield "point", {"ts": parsers.parse_time(p["timestamp"]), "lat": ll[0], "lon": ll[1],
                                    "accuracy_m": p.get("accuracyMeters")}
            span = move.get("duration", {})
            for key, stamp in (("startLocation", "startTimestamp"), ("endLocation", "endTimestamp")):
                ll = _e7(move.get(key))
                if ll and span.get(stamp):
                    yield "point", {"ts": parsers.parse_time(span[stamp]), "lat": ll[0], "lon": ll[1]}


def saved_places(stream, name: str) -> Iterator[tuple[str, dict]]:
    for f in items(stream, "features.item"):
        p = f.get("properties") or {}
        when = p.get("date") or p.get("Published") or p.get("Updated")
        if not when:
            continue
        loc = p.get("location") or p.get("Location") or {}
        title = loc.get("name") or loc.get("Business Name") or p.get("Title")
        coords = (f.get("geometry") or {}).get("coordinates") or [0, 0]
        where = f"{coords[1]}, {coords[0]}" if parsers.valid(coords[1], coords[0]) else None
        detail = " | ".join(x for x in (loc.get("address") or loc.get("Address"), where) if x)
        yield activity("saved places", parsers.parse_time(when), title,
                       p.get("google_maps_url") or p.get("Google Maps URL"), detail)


def keep_note(stream, name: str) -> Iterator[tuple[str, dict]]:
    n = json.loads(stream.read())
    if not isinstance(n, dict) or not n.get("createdTimestampUsec") or n.get("isTrashed"):
        return
    text = n.get("textContent") or "\n".join(i.get("text", "") for i in n.get("listContent") or [])
    ts = dt.datetime.fromtimestamp(int(n["createdTimestampUsec"]) / 1e6, UTC)
    yield activity("keep", ts, n.get("title") or (text or "").split("\n")[0][:80], None, text)


# ---------- Fit ----------
def fit_daily(stream, name: str) -> Iterator[tuple[str, dict]]:
    reader = csv.DictReader(io.StringIO(stream.read().decode("utf-8-sig", "replace")))
    for row in reader:
        try:
            day = dt.date.fromisoformat(row.get("Date", ""))
        except ValueError:
            continue
        for column, value in row.items():
            if column in (None, "Date") or value in (None, ""):
                continue
            try:
                number = float(value)
            except (TypeError, ValueError):
                continue
            yield "metric", {"date": day, "metric": clean(column, 100), "value": number}


# ---------- Fit: activities, heart rate, locations ----------
HEART_MEMBER = "derived_com.google.heart_rate.bpm_com.google.android.gms_merge_heart_rate_bpm.json"
LOCATION_MEMBERS = ("derived_com.google.location.sample_com.google.android.gms_merge_location_samples.json",
                    "raw_com.google.location.sample_com.google.android.apps.fitness_active_mode_location.json")


def _health(kind: str, uid: str, start, end, value, unit, device=None, **data) -> tuple[str, dict]:
    return "health", {"type": kind, "uid": uid, "start_ts": start, "end_ts": end, "value": value, "unit": unit,
                      "device": clean(device, 300), "data": json.dumps(data)}


def _nanos(value) -> dt.datetime:
    return dt.datetime.fromtimestamp(int(value) / 1e9, UTC)


def _fit_points(stream) -> Iterator[tuple[dict, list]]:
    for p in items(stream, "Data Points.item"):
        values = [v.get("value", {}).get("fpVal") for v in p.get("fitValue") or []]
        if p.get("startTimeNanos") and values and values[0] is not None:
            yield p, values


def fit_heart(stream, name: str) -> Iterator[tuple[str, dict]]:
    for p, values in _fit_points(stream):
        ts = _nanos(p["startTimeNanos"])
        if plausible(ts) and 20 <= values[0] <= 260:
            yield _health("heart_rate", str(p["startTimeNanos"]), ts, _nanos(p.get("endTimeNanos") or p["startTimeNanos"]),
                          values[0], "bpm", p.get("originDataSourceId"))


def fit_locations(stream, name: str) -> Iterator[tuple[str, dict]]:
    """Samples of latitude, longitude, accuracy and altitude."""
    for p, values in _fit_points(stream):
        if len(values) < 2 or values[1] is None or not parsers.valid(values[0], values[1]):
            continue
        ts = _nanos(p["startTimeNanos"])
        if plausible(ts):
            extra = (values + [None, None])[2:4]
            yield "point", {"source": "google-fit", "ts": ts, "lat": values[0], "lon": values[1],
                            "accuracy_m": extra[0], "altitude_m": extra[1]}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def fit_activity(stream, name: str) -> Iterator[tuple[str, dict]]:
    """One TCX file: each activity as an exercise session, plus any positions in its track."""
    root = ElementTree.fromstring(stream.read())
    for act in (e for e in root.iter() if _local(e.tag) == "Activity"):
        seconds = metres = calories = 0.0
        start = None
        for lap in (e for e in act if _local(e.tag) == "Lap"):
            start = start or lap.get("StartTime")
            for child in lap:
                if _local(child.tag) in ("TotalTimeSeconds", "DistanceMeters", "Calories") and child.text:
                    number = float(child.text)
                    if _local(child.tag) == "TotalTimeSeconds":
                        seconds += number
                    elif _local(child.tag) == "DistanceMeters":
                        metres += number
                    else:
                        calories += number
        if not start:
            continue
        ts = parsers.parse_time(start)
        if not plausible(ts):
            continue
        sport = clean((act.get("Sport") or "exercise").replace("_", " "), 100)
        yield _health("exercise", f"{start} {sport}", ts, ts + dt.timedelta(seconds=seconds), round(seconds / 60, 1),
                      "min", None, sport=sport, distance_m=round(metres), calories=round(calories))
        for point in (e for e in act.iter() if _local(e.tag) == "Trackpoint"):
            values = {_local(e.tag): e.text for e in point.iter()}
            if values.get("Time") and values.get("LatitudeDegrees") and values.get("LongitudeDegrees"):
                lat, lon = float(values["LatitudeDegrees"]), float(values["LongitudeDegrees"])
                if parsers.valid(lat, lon):
                    yield "point", {"source": "google-fit", "ts": parsers.parse_time(values["Time"]), "lat": lat,
                                    "lon": lon, "altitude_m": float(values["AltitudeMeters"])
                                    if values.get("AltitudeMeters") else None}


# ---------- Tasks ----------
def tasks(stream, name: str) -> Iterator[tuple[str, dict]]:
    """Each task once, at the time it was completed (else scheduled, else created)."""
    doc = json.loads(stream.read())
    for listing in doc.get("items") or []:
        for task in listing.get("items") or []:
            when = task.get("completed") or task.get("scheduled_time") or task.get("due") or task.get("created")
            if not when or not task.get("title"):
                continue
            ts = parsers.parse_time(when)
            if plausible(ts):
                detail = " | ".join(x for x in (listing.get("title"), task.get("status"), task.get("notes")) if x)
                yield activity("tasks", ts, task["title"], None, detail)


# ---------- Google Chat ----------
CHAT_TIME = re.compile(r"^\w+, (\w+) (\d{1,2}), (\d{4}) at (\d{1,2}):(\d\d):(\d\d)\s*([AP]M) UTC$")


def chat_time(text: str) -> dt.datetime | None:
    """'Thursday, December 21, 2017 at 10:18:55 PM UTC' (English exports)."""
    m = CHAT_TIME.match(" ".join((text or "").split()))
    month = m and MONTHS.get(m.group(1)[:3].lower())
    if not month:
        return None
    hour = int(m.group(4)) % 12 + (12 if m.group(7) == "PM" else 0)
    return dt.datetime(int(m.group(3)), month, int(m.group(2)), hour, int(m.group(5)), int(m.group(6)), tzinfo=UTC)


def google_chat(stream, name: str) -> Iterator[tuple[str, dict]]:
    """One conversation. Who "I" am is only known from the archive's account: see chat_message."""
    parts = name.split("/")
    thread = clean(parts[-2] if len(parts) > 1 else "chat", 200)
    messages = json.loads(stream.read()).get("messages") or []
    voices = {}
    for m in messages:
        creator = m.get("creator") or {}
        if creator.get("email"):
            voices[creator["email"].lower()] = clean(creator.get("name"), 300)
    unread = 0
    for m in messages:
        ts = chat_time(m.get("created_date"))
        text = m.get("text") or ", ".join(f"[file] {f.get('original_name', '')}" for f in m.get("attached_files") or [])
        if not ts:
            unread += bool(text)
            continue
        if not text:
            continue
        sender = ((m.get("creator") or {}).get("email") or "").lower()
        yield "chat", {"ts": ts, "address": thread, "sender": sender, "voices": voices, "body": clean(text),
                       "dedupe": parsers.dedupe_key("google-chat", m.get("message_id") or thread, int(ts.timestamp()),
                                                    sender, None if m.get("message_id") else text)}
    if unread:
        yield "skipped", {"what": "chat messages without a readable date", "count": unread}


def chat_message(row: dict, account: str) -> dict:
    """A google_chat row as a message of `account`."""
    row = dict(row)
    sender, voices = row.pop("sender"), row.pop("voices")
    mine = parsers.normalise_account(sender) == account
    others = [n for e, n in voices.items() if parsers.normalise_account(e) != account]
    contact = (others[0] if len(others) == 1 else None) if mine else voices.get(sender)
    return {**row, "channel": "google-chat", "source": "google-chat", "direction": "out" if mine else "in",
            "contact": contact}


# ---------- Google Voice ----------
VOID = {"br", "meta", "img", "hr", "input", "link"}
VOICE_CALLS = {"Placed": "out", "Received": "in", "Missed": "missed", "Voicemail": "voicemail", "Recorded": "other"}
DURATION = re.compile(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$")


class _Voice(HTMLParser):
    """Google Voice writes microformats: messages in a chat log, or one call per file."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, set]] = []
        self.messages: list[dict] = []
        self.participants: list[str] = []
        self.call: dict = {}

    def inside(self, cls: str) -> bool:
        return any(cls in classes for _, classes in self.stack)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = set((a.get("class") or "").split())
        if tag == "div" and "message" in classes:
            self.messages.append({"ts": None, "tel": "", "name": "", "body": ""})
        message = self.messages[-1] if self.messages and self.inside("message") else None
        if tag == "abbr" and "dt" in classes and message:
            message["ts"] = a.get("title")
        elif tag == "abbr" and "published" in classes:
            self.call["ts"] = a.get("title")
        elif tag == "abbr" and "duration" in classes:
            self.call["duration"] = a.get("title")
        elif tag == "a" and "tel" in classes:
            tel = (a.get("href") or "").removeprefix("tel:")
            if message:
                message["tel"] = tel
            elif self.inside("participants"):
                self.participants.append(tel)
            elif self.inside("contributor"):
                self.call["tel"] = tel
        if tag == "br" and message and self.stack and self.stack[-1][0] == "q":
            message["body"] += "\n"
        if tag not in VOID:
            self.stack.append((tag, classes))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        if not self.stack:
            return
        tag, classes = self.stack[-1]
        if self.inside("message"):
            if "fn" in classes:
                self.messages[-1]["name"] += data
            elif any(t == "q" for t, _ in self.stack):
                self.messages[-1]["body"] += data
        elif "fn" in classes and self.inside("contributor"):
            self.call["name"] = self.call.get("name", "") + data
        elif "full-text" in classes:
            self.call["text"] = self.call.get("text", "") + data


def voice(stream, name: str) -> Iterator[tuple[str, dict]]:
    base = posixpath.basename(name).rsplit(".", 1)[0]
    pieces = base.split(" - ")
    title = pieces[0].strip()
    numbered = bool(re.fullmatch(r"\+?[\d ()-]+", title))
    parser = _Voice()
    parser.feed(stream.read().decode("utf-8", "replace"))
    parser.close()
    kind = pieces[1] if len(pieces) > 2 else None
    if kind in VOICE_CALLS:
        call = parser.call
        if not call.get("ts"):
            return
        ts = parsers.parse_time(call["ts"]).astimezone(UTC)
        address = parsers.normalise_address(call.get("tel") or (title if numbered else ""))
        contact = clean(call.get("name"), 300) or (None if numbered else clean(title, 300))
        m = DURATION.match(call.get("duration") or "")
        seconds = sum(int(v or 0) * f for v, f in zip(m.groups(), (3600, 60, 1))) if m else 0
        yield "call", {"source": "google-voice", "ts": ts, "direction": VOICE_CALLS[kind], "address": address,
                       "contact": contact, "duration_s": seconds,
                       "dedupe": parsers.dedupe_key("gv-call", int(ts.timestamp()), address, VOICE_CALLS[kind])}
        transcript = clean(call.get("text"))
        if transcript:
            yield "message", {"source": "google-voice", "channel": "voicemail", "ts": ts, "direction": "in",
                              "address": address, "contact": contact, "body": transcript,
                              "dedupe": parsers.dedupe_key("gv-voicemail", int(ts.timestamp()), address)}
        return
    group = title == "Group Conversation"
    people = [parsers.normalise_address(p) for p in parser.participants if p]
    other = next((m for m in parser.messages if m["name"].strip() != "Me" and m["tel"]), None)
    for m in parser.messages:
        if not m["ts"]:
            continue
        ts = parsers.parse_time(m["ts"]).astimezone(UTC)
        mine = m["name"].strip() == "Me"
        if group:
            address = ",".join(sorted(people)) if mine else parsers.normalise_address(m["tel"])
            contact = None if mine else clean(m["name"], 300)
        else:
            address = parsers.normalise_address(other["tel"] if other else title)
            contact = clean(other["name"] if other else None, 300) or (None if numbered else clean(title, 300))
        body = clean(m["body"])
        yield "message", {"source": "google-voice", "channel": "voice", "ts": ts, "direction": "out" if mine else "in",
                          "address": address or "unknown", "contact": contact, "body": body,
                          "dedupe": parsers.dedupe_key("gv-message", m["ts"], address, mine, body)}


# ---------- iCalendar / vCard ----------
def unfold(stream) -> Iterator[str]:
    held: list[str] | None = None
    for raw in lines(stream):
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if line[:1] in (" ", "\t") and held is not None:
            held.append(line[1:])
            continue
        if held is not None:
            yield "".join(held)
        held = [line]
    if held is not None:
        yield "".join(held)


def content_line(line: str) -> tuple[str, dict, str]:
    """'item1.EMAIL;TYPE=work:a@b' -> ('EMAIL', {'TYPE': 'work'}, 'a@b')."""
    quoted, cut = False, -1
    for i, c in enumerate(line):
        if c == '"':
            quoted = not quoted
        elif c == ":" and not quoted:
            cut = i
            break
    if cut < 0:
        return "", {}, ""
    head = line[:cut].split(";")
    params = {k.upper(): v.strip('"') for k, _, v in (p.partition("=") for p in head[1:])}
    return head[0].rsplit(".", 1)[-1].upper(), params, line[cut + 1:]


def unescape(value: str) -> str:
    return re.sub(r"\\(.)", lambda m: "\n" if m.group(1) in "nN" else m.group(1), value)


def ics_time(value: str, params: dict, default_zone: str) -> tuple[dt.datetime, bool] | None:
    def zone(name):
        try:
            return zoneinfo.ZoneInfo(name)
        except (zoneinfo.ZoneInfoNotFoundError, ValueError):
            return UTC
    try:
        if len(value) == 8:  # all-day: midnight local, so it lands on the right day
            return dt.datetime.strptime(value, "%Y%m%d").replace(tzinfo=zone(default_zone)), True
        t = dt.datetime.strptime(value.rstrip("Z"), "%Y%m%dT%H%M%S")
    except ValueError:
        return None
    return t.replace(tzinfo=UTC if value.endswith("Z") else zone(params.get("TZID", default_zone))), False


def calendar(stream, name: str, default_zone: str = "UTC") -> Iterator[tuple[str, dict]]:
    """Events as written; recurring events are stored once, with their rule."""
    cal = posixpath.basename(name).rsplit(".", 1)[0]
    event: dict | None = None
    nested = 0
    for line in unfold(stream):
        key, params, value = content_line(line)
        if key == "BEGIN":
            if value == "VEVENT":
                event, nested = {}, 0
            elif event is not None:
                nested += 1  # VALARM
        elif key == "END":
            if value == "VEVENT" and event is not None:
                start = event.get("DTSTART")
                start = start and ics_time(start[0], start[1], default_zone)
                if start and 1900 <= start[0].year <= 2200:
                    end = event.get("DTEND")
                    end = end and ics_time(end[0], end[1], default_zone)
                    text = {k: clean(unescape(event[k][0]), 5000) if k in event else None
                            for k in ("SUMMARY", "LOCATION", "DESCRIPTION")}
                    uid, rid, rule = (event.get(k, (None,))[0] for k in ("UID", "RECURRENCE-ID", "RRULE"))
                    yield "event", {
                        "start_ts": start[0], "end_ts": end[0] if end else None, "all_day": start[1],
                        "calendar": clean(cal, 200), "summary": text["SUMMARY"], "location": text["LOCATION"],
                        "description": text["DESCRIPTION"], "rrule": clean(rule, 500),
                        "dedupe": parsers.dedupe_key("event", uid or text["SUMMARY"], rid,
                                                     int(start[0].timestamp()))}
                event = None
            elif nested:
                nested -= 1
        elif event is not None and not nested and key:
            event[key] = (value, params)


def contacts(stream, name: str) -> Iterator[tuple[str, dict]]:
    card: dict | None = None
    for line in unfold(stream):
        key, _, value = content_line(line)
        if key == "BEGIN" and value.upper() == "VCARD":
            card = {"emails": set(), "phones": set()}
        elif card is None:
            continue
        elif key == "END":
            full = card.get("name")
            if full or card["emails"] or card["phones"]:
                emails, phones = sorted(card["emails"]), sorted(card["phones"])
                yield "contact", {"name": full, "emails": emails, "phones": phones, "org": card.get("org"),
                                  "birthday": card.get("bday"),
                                  "dedupe": parsers.dedupe_key("contact", full, *emails, "|", *phones)}
            card = None
        elif key == "FN":
            card["name"] = clean(unescape(value), 300)
        elif key == "EMAIL" and "@" in value:
            card["emails"].add(clean(value.lower(), 320))
        elif key == "TEL" and value.strip():
            card["phones"].add(parsers.normalise_address(value.removeprefix("tel:")))
        elif key == "ORG":
            card["org"] = clean(unescape(value).strip(";").replace(";", ", "), 300)
        elif key == "BDAY":
            card["bday"] = clean(value, 40)


# ---------- Mail (mbox) ----------
FROM_LINE = re.compile(rb"^From \S+ +[A-Z][a-z]{2} [A-Z][a-z]{2} +\d")


def split_mbox(stream) -> Iterator[bytes]:
    buf: list[bytes] = []
    size, started = 0, False
    for line in lines(stream):
        if line.startswith(b"From ") and FROM_LINE.match(line):
            if started:
                yield b"".join(buf)
            buf, size, started = [], 0, True
        elif started and size < MAX_MESSAGE:
            if line.startswith(b">") and line.lstrip(b">").startswith(b"From "):
                line = line[1:]
            buf.append(line)
            size += len(line)
    if started:
        yield b"".join(buf)


class _Text(HTMLParser):
    SKIP = {"script", "style", "head", "title"}
    BREAK = {"p", "br", "div", "tr", "li", "h1", "h2", "h3", "h4"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.depth += 1
        elif tag in self.BREAK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.depth:
            self.depth -= 1

    def handle_data(self, data):
        if not self.depth:
            self.out.append(data)


def mail_message(raw: bytes, now: dt.datetime) -> dict | None:
    try:
        msg = email.message_from_bytes(raw, policy=email.policy.default)
        raw_items = list(msg.raw_items())
    except Exception:
        return None

    def header(name):
        try:
            v = msg[name]
        except Exception:  # malformed header: fall back to its raw text
            v = next((v for k, v in raw_items if k.lower() == name.lower()), None)
        return None if v is None else clean(v, 20000)

    def people(name):
        value = header(name)
        return [(clean(n, 300), a.strip().lower()) for n, a in getaddresses([value]) if "@" in a] if value else []

    ts = None
    for value in (header("Date"), (header("Received") or "").rsplit(";", 1)[-1]):
        try:
            d = parsedate_to_datetime(value)
            d = d if d.tzinfo else d.replace(tzinfo=UTC)
            if 1990 <= d.year and d <= now + dt.timedelta(days=2):
                ts = d.astimezone(UTC)
                break
        except Exception:
            continue
    if ts is None:
        return None
    ids = re.findall(r"<([^<>\s]+)>", header("Message-ID") or "")
    refs = re.findall(r"<([^<>\s]+)>", header("References") or header("In-Reply-To") or "")
    message_id = ids[0] if ids else "sha256:" + hashlib.sha256(raw).hexdigest()
    labels = [x.strip().strip('"') for x in next(csv.reader([header("X-Gmail-Labels") or ""], skipinitialspace=True), [])]
    labels = [x for x in labels if x]
    sender = people("From")
    body, attachments = None, 0
    try:
        attachments = sum(1 for p in msg.walk() if p.get_content_disposition() == "attachment")
        part = msg.get_body(preferencelist=("plain", "html"))
        if part is not None:
            body = part.get_content()
            if part.get_content_subtype() == "html":
                text = _Text()
                text.feed(body)
                text.close()
                body = "".join(text.out)
            body = re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t ]+", " ", body.replace("\r\n", "\n")))
    except Exception:
        pass  # keep the headers of a message whose body cannot be decoded
    return {
        "ts": ts, "message_id": message_id[:900], "thread_id": (refs[0] if refs else message_id)[:900],
        "direction": "sent" if "Sent" in labels else "received",
        "from_addr": sender[0][1][:320] if sender else None, "from_name": sender[0][0] if sender else None,
        "to_addrs": [a[:320] for _, a in people("To")], "cc_addrs": [a[:320] for _, a in people("Cc")],
        "subject": clean(header("Subject"), 2000), "body": clean(body), "labels": labels,
        "is_spam": "Spam" in labels, "is_trash": "Trash" in labels, "attachments": attachments,
    }


def mbox(stream, name: str) -> Iterator[tuple[str, dict]]:
    now = dt.datetime.now(UTC)
    skipped = 0
    for raw in split_mbox(stream):
        row = mail_message(raw, now)
        if row:
            yield "email", row
        else:
            skipped += 1
    if skipped:
        yield "skipped", {"what": "mail messages without a usable date", "count": skipped}


# ---------- which account is this? ----------
EXPORT_RE = re.compile(r"takeout-\d{8}T\d{6}Z")
SUBSCRIBER_RE = re.compile(r"(?:^|/)([^/\s]+@[^/\s]+?)\.SubscriberInfo\.html$")


def export_id(filename: str) -> str | None:
    """Parts of one export share this prefix; two accounts' exports do not."""
    m = EXPORT_RE.search(filename)
    return m.group(0) if m else None


def _majority(votes: dict[str, int]) -> str | None:
    total = sum(votes.values())
    if total >= 5:
        best = max(votes, key=votes.get)
        if votes[best] >= 0.6 * total:
            return best
    return None


def mailbox_owner(stream, limit: int = 2000) -> str | None:
    """Gmail stamps received mail with Delivered-To: the account; failing that, who sent
    the mail labelled Sent."""
    parser = email.parser.BytesHeaderParser(policy=email.policy.compat32)
    delivered: dict[str, int] = {}
    sent: dict[str, int] = {}
    for n, raw in enumerate(split_mbox(stream)):
        if n >= limit:
            break
        msg = parser.parsebytes(raw[:65536])
        if "Sent" in str(msg.get("X-Gmail-Labels", "")).split(","):
            votes, values = sent, [str(msg.get("From", ""))]
        else:  # the first header is the final delivery, even for forwarded mail
            votes, values = delivered, [str(msg.get("Delivered-To", ""))]
        for _, addr in getaddresses(values):
            if "@" in addr:
                key = parsers.normalise_account(addr)
                votes[key] = votes.get(key, 0) + 1
    return _majority(delivered) or _majority(sent)


def detect_account(path: str) -> str | None:
    """None when the archive does not say clearly; never a guess."""
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            for name in names:
                m = SUBSCRIBER_RE.search(name)
                if m:
                    return parsers.normalise_account(m.group(1))
            for name in names:
                if name.lower().endswith(".mbox"):
                    with zf.open(name) as fh:
                        owner = mailbox_owner(fh)
                    if owner:
                        return owner
        return None
    with tarfile.open(path, mode="r|*") as tf:
        for info in tf:
            m = SUBSCRIBER_RE.search(info.name)
            if m:
                return parsers.normalise_account(m.group(1))
            if info.isfile() and info.name.lower().endswith(".mbox"):
                owner = mailbox_owner(tf.extractfile(info))
                if owner:
                    return owner
    return None


# ---------- Google Pay and Wallet ----------
def wallet(stream, name: str) -> Iterator[tuple[str, dict]]:
    """Purchases and passes. Card numbers and tokens in the export are never read."""
    for t in items(stream, "transactions.item"):
        who = (t.get("counterpartyDetails") or {}).get("name")
        try:
            ts = dt.datetime.strptime(str(t.get("occurredTime")), "%Y-%m-%d %H:%M:%S UTC").replace(tzinfo=UTC)
        except ValueError:
            continue
        bought = [i.get("name") for r in t.get("receipts") or [] for i in r.get("item") or [] if i.get("name")]
        detail = " · ".join(filter(None, ((t.get("status") or "").lower(), ", ".join(bought))))
        if who and plausible(ts):
            yield activity("Google Wallet", ts, who, detail=detail)


def pay(stream, name: str, zone: str = "UTC") -> Iterator[tuple[str, dict]]:
    """Google Pay's two CSVs: purchases from Google, and money sent or asked for."""
    for r in csv.DictReader(io.StringIO(stream.read().decode("utf-8-sig", "replace"))):
        text = " ".join(str(r.get("Time") or "").split())  # a narrow no-break space before AM/PM
        try:
            ts = dt.datetime.strptime(text, "%b %d, %Y, %I:%M %p").replace(tzinfo=zoneinfo.ZoneInfo(zone))
        except ValueError:
            continue
        amount = " ".join(str(r.get("Amount") or "").split())
        detail = " · ".join(filter(None, (r.get("Product"), r.get("Memo"), r.get("Status"), amount)))
        if plausible(ts) and r.get("Description"):
            yield activity("Google Pay", ts, r["Description"], detail=detail)


def payment_handler(name: str) -> Handler | None:
    parts = name.split("/")
    if "Google Wallet" in parts and parts[-1] == "Transactions.json":
        return wallet
    if "Google Pay" in parts and (re.match(r"transactions_\d+\.csv$", parts[-1]) or parts[-1] == "Money sends and requests.csv"):
        return pay
    return None


# ---------- archive walking ----------
Handler = Callable[[object, str], Iterator[tuple[str, dict]]]


def handler_for(name: str) -> Handler | None:
    parts = name.split("/")
    base, low = parts[-1], name.lower()
    if "Google Photos" in parts:
        return None
    if "Chrome" in parts and base in ("History.json", "BrowserHistory.json"):
        return chrome_history
    if base in ("MyActivity.json", "watch-history.json", "search-history.json"):
        return activity_json
    if base in ("MyActivity.html", "watch-history.html", "search-history.html"):
        return activity_html
    if base == "Records.json" and any("Location History" in p for p in parts):
        return location_records
    if "Semantic Location History" in parts and low.endswith(".json"):
        return semantic_history
    if base == "Saved Places.json":
        return saved_places
    if "Keep" in parts and low.endswith(".json"):
        return keep_note
    if "Fit" in parts and base == "Daily activity metrics.csv":
        return fit_daily
    if "Calendar" in parts and low.endswith(".ics"):
        return calendar
    if "Contacts" in parts and low.endswith(".vcf"):
        return contacts
    if "Fit" in parts and "Activities" in parts and low.endswith(".tcx"):
        return fit_activity
    if "Fit" in parts and base == HEART_MEMBER:
        return fit_heart
    if "Fit" in parts and base in LOCATION_MEMBERS:
        return fit_locations
    if "Tasks" in parts and base == "Tasks.json":
        return tasks
    if "Google Chat" in parts and base == "messages.json":
        return google_chat
    if "Voice" in parts and "Calls" in parts and low.endswith(".html"):
        return voice
    if low.endswith(".mbox"):
        return mbox
    return payment_handler(name)


def members(path: str) -> Iterator[tuple[str, Callable[[], object] | None]]:
    """(name, opener) for every file in the archive; opener is None when nothing reads it.

    Each opener must be used before advancing: a .tgz is read as one forward stream.
    """
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as zf:
            for info in zf.infolist():
                if not info.is_dir():
                    yield info.filename, (lambda i=info: zf.open(i)) if handler_for(info.filename) else None
        return
    with tarfile.open(path, mode="r|*") as tf:
        for info in tf:
            if info.isfile():
                yield info.name, (lambda i=info: tf.extractfile(i)) if handler_for(info.name) else None


def skip_group(name: str) -> str:
    """'Takeout/Drive/a/b.pdf' -> 'Drive'."""
    parts = [p for p in name.split("/") if p]
    if len(parts) > 1 and parts[0] == "Takeout":
        parts = parts[1:]
    return parts[0] if len(parts) > 1 else "other files"
