"""Pure parsers for Phase 1 sources. No database access here, so they are unit-testable.

Each parser yields plain dicts. Timestamps are timezone-aware datetimes.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Iterator

LATLNG_RE = re.compile(r"(-?\d+(?:\.\d+)?)\s*°?\s*,\s*(-?\d+(?:\.\d+)?)")


def parse_time(value: str) -> dt.datetime:
    t = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def parse_latlng(value) -> tuple[float, float] | None:
    """'40.0001°, -75.0001°', 'geo:40.0,-75.0' or {'latLng': ...}."""
    if isinstance(value, dict):
        value = value.get("latLng") or value.get("LatLng")
    if not isinstance(value, str):
        return None
    m = LATLNG_RE.search(value)
    if not m:
        return None
    lat, lon = float(m.group(1)), float(m.group(2))
    return (lat, lon) if valid(lat, lon) else None


def valid(lat: float, lon: float) -> bool:
    return -90 <= lat <= 90 and -180 <= lon <= 180 and not (lat == 0 and lon == 0)


# ---------- Google Maps Timeline ----------
def google_timeline(doc: dict) -> Iterator[tuple[str, dict]]:
    """Android on-device export (semanticSegments/rawSignals) or old Takeout Records.json.

    Yields ("point", {...}) and ("visit", {...}).
    """
    for seg in doc.get("semanticSegments", []):
        for p in seg.get("timelinePath", []):
            ll = parse_latlng(p.get("point"))
            if ll and p.get("time"):
                yield "point", {"ts": parse_time(p["time"]), "lat": ll[0], "lon": ll[1]}
        visit = seg.get("visit")
        if visit and seg.get("startTime") and seg.get("endTime"):
            top = visit.get("topCandidate", {})
            ll = parse_latlng(top.get("placeLocation"))
            yield "visit", {
                "start_ts": parse_time(seg["startTime"]),
                "end_ts": parse_time(seg["endTime"]),
                "lat": ll[0] if ll else None,
                "lon": ll[1] if ll else None,
                "place_id": top.get("placeId") or top.get("placeID"),
                "label": top.get("semanticType"),
            }
    for sig in doc.get("rawSignals", []):
        pos = sig.get("position")
        if not pos or not pos.get("timestamp"):
            continue
        ll = parse_latlng(pos.get("LatLng") or pos.get("latLng"))
        if ll:
            yield "point", {
                "ts": parse_time(pos["timestamp"]), "lat": ll[0], "lon": ll[1],
                "accuracy_m": pos.get("accuracyMeters"), "altitude_m": pos.get("altitudeMeters"),
                "speed_mps": pos.get("speedMetersPerSecond"),
            }
    for loc in doc.get("locations", []):  # Records.json
        if "latitudeE7" not in loc or "longitudeE7" not in loc:
            continue
        lat, lon = loc["latitudeE7"] / 1e7, loc["longitudeE7"] / 1e7
        if loc.get("timestamp"):
            ts = parse_time(loc["timestamp"])
        elif loc.get("timestampMs"):
            ts = dt.datetime.fromtimestamp(int(loc["timestampMs"]) / 1000, dt.timezone.utc)
        else:
            continue
        if valid(lat, lon):
            yield "point", {"ts": ts, "lat": lat, "lon": lon, "accuracy_m": loc.get("accuracy"),
                            "altitude_m": loc.get("altitude"), "speed_mps": loc.get("velocity")}


def load_timeline(path) -> Iterator[tuple[str, dict]]:
    with open(path, "rb") as fh:
        doc = json.load(fh)
    if isinstance(doc, list):  # iOS export shape is not supported
        raise ValueError("unsupported timeline export (top level is a list)")
    yield from google_timeline(doc)


# ---------- SMS Backup & Restore ----------
def normalise_address(addr: str, default_cc: str = "1") -> str:
    """E.164 for phone numbers (US default); other senders (short codes, names) lower-cased."""
    addr = (addr or "").strip()
    if not addr or re.search(r"[A-Za-z@]", addr):
        return addr.lower() or "unknown"
    digits = re.sub(r"\D", "", addr)
    if addr.startswith("+"):
        return "+" + digits
    if len(digits) == 10:
        return f"+{default_cc}{digits}"
    if len(digits) == 11 and digits.startswith(default_cc):
        return "+" + digits
    return digits or "unknown"


def _ms(value: str) -> dt.datetime:
    return dt.datetime.fromtimestamp(int(value) / 1000, dt.timezone.utc)


def _clean(value: str | None) -> str | None:
    return None if value in (None, "", "null", "(Unknown)") else value.replace("\x00", "")


def dedupe_key(*parts) -> bytes:
    return hashlib.sha256("\x1f".join("" if p is None else str(p) for p in parts).encode()).digest()


SMS_TYPE = {"1": "in", "2": "out"}
MMS_BOX = {"1": "in", "2": "out"}
CALL_TYPE = {"1": "in", "2": "out", "3": "missed", "4": "voicemail", "5": "rejected", "6": "blocked"}


SURROGATE_PAIR = re.compile(rb"&#(5[5-6]\d{3});&#(5[6-7]\d{3});")
BAD_REF = re.compile(rb"&#(\d{1,7});")
TAIL_REF = re.compile(rb"&#(5\d{4});$")


def _fix_refs(data: bytes) -> bytes:
    """SMS Backup & Restore writes emoji as two UTF-16 surrogate references, which is not
    legal XML. Join the pairs; drop any other reference XML 1.0 forbids."""
    def pair(m):
        hi, lo = int(m.group(1)), int(m.group(2))
        if 0xD800 <= hi <= 0xDBFF and 0xDC00 <= lo <= 0xDFFF:
            return b"&#%d;" % (0x10000 + ((hi - 0xD800) << 10) + (lo - 0xDC00))
        return m.group(0)

    def legal(m):
        c = int(m.group(1))
        ok = c in (9, 10, 13) or 0x20 <= c <= 0xD7FF or 0xE000 <= c <= 0xFFFD or 0x10000 <= c <= 0x10FFFF
        return m.group(0) if ok else b""

    return BAD_REF.sub(legal, SURROGATE_PAIR.sub(pair, data))


class XmlSanitiser:
    """File wrapper that applies _fix_refs while streaming, never splitting a reference pair."""

    def __init__(self, fh):
        self.fh, self.held = fh, b""

    def read(self, size: int = 65536) -> bytes:
        while True:
            chunk = self.fh.read(size if size and size > 0 else 65536)
            data = self.held + chunk
            if not chunk:
                self.held = b""
                return _fix_refs(data)
            # keep a tail that may hold an unfinished reference, or the first half of a pair
            cut = data.rfind(b"&", max(len(data) - 16, 0))
            if cut == -1 or b";" in data[cut:]:
                cut = len(data)
            tail = TAIL_REF.search(data, max(cut - 8, 0), cut)
            if tail and 0xD800 <= int(tail.group(1)) <= 0xDBFF:  # high half: its partner follows
                cut = tail.start()
            self.held, data = data[cut:], data[:cut]
            out = _fix_refs(data)
            if out:  # an empty result would read as end of file
                return out


def sms_backup(path) -> Iterator[tuple[str, dict]]:
    """Streams sms-*.xml and calls-*.xml. Yields ("message", ...) and ("call", ...).

    Backups can be several GB (MMS attachments are inline base64), so elements are cleared
    as soon as they are read. Attachment data is not imported.
    """
    with open(path, "rb") as fh:
        yield from _sms_elements(XmlSanitiser(fh))


def _sms_elements(source) -> Iterator[tuple[str, dict]]:
    context = ET.iterparse(source, events=("start", "end"))
    _, root = next(context)
    depth = 1
    for event, el in context:
        if event == "start":
            depth += 1
            continue
        depth -= 1
        if depth != 1:
            if el.tag == "part" and "data" in el.attrib:
                del el.attrib["data"]  # drop attachment payloads early
            continue
        a = el.attrib
        if el.tag == "sms" and a.get("date"):
            addr = normalise_address(a.get("address", ""))
            direction = SMS_TYPE.get(a.get("type", ""), "other")
            body = _clean(a.get("body"))
            yield "message", {"ts": _ms(a["date"]), "channel": "sms", "direction": direction,
                              "address": addr, "contact": _clean(a.get("contact_name")), "body": body,
                              "dedupe": dedupe_key("sms", a["date"], addr, direction, body)}
        elif el.tag == "mms" and a.get("date"):
            raw = a.get("address", "")
            addr = "~".join(sorted(normalise_address(x) for x in raw.split("~") if x)) or "unknown"
            direction = MMS_BOX.get(a.get("msg_box", ""), "other")
            texts = [p.get("text") for p in el.iter("part") if p.get("ct") == "text/plain"]
            body = _clean("\n".join(t for t in texts if t and t != "null"))
            yield "message", {"ts": _ms(a["date"]), "channel": "mms", "direction": direction,
                              "address": addr, "contact": _clean(a.get("contact_name")), "body": body,
                              "dedupe": dedupe_key("mms", a["date"], addr, direction, a.get("m_id"), body)}
        elif el.tag == "call" and a.get("date"):
            addr = normalise_address(a.get("number", ""))
            direction = CALL_TYPE.get(a.get("type", ""), "other")
            duration = int(a.get("duration") or 0)
            yield "call", {"ts": _ms(a["date"]), "direction": direction, "address": addr,
                           "contact": _clean(a.get("contact_name")), "duration_s": duration,
                           "dedupe": dedupe_key("call", a["date"], addr, direction, duration)}
        el.clear()
        root.clear()


def normalise_account(value: str | None) -> str | None:
    """The label that keeps several accounts' exports apart (normally the account's address)."""
    value = " ".join((value or "").split()).lower()[:120].replace("\x00", "")
    if value.endswith("@googlemail.com"):
        value = value[: -len("googlemail.com")] + "gmail.com"
    return value or None


# ---------- health batches from the phone app ----------
MAX_BATCH = 5000
TYPE_RE = re.compile(r"^[a-z][a-z0-9_]{0,59}$")


def health_batch(payload) -> tuple[list[dict], list[dict], list[dict]]:
    """Validates {"samples": [...], "deleted": [...], "daily": [...]}. Raises ValueError."""
    if not isinstance(payload, dict):
        raise ValueError("expected an object")
    lists = [payload.get(k) or [] for k in ("samples", "deleted", "daily")]
    if not all(isinstance(x, list) and all(isinstance(i, dict) for i in x) for x in lists):
        raise ValueError("samples, deleted and daily must be lists of objects")
    if sum(map(len, lists)) > MAX_BATCH:
        raise ValueError(f"at most {MAX_BATCH} items per batch")

    def text(item, key, limit, required=False):
        v = item.get(key)
        if v is None and not required:
            return None
        if not isinstance(v, str) or (required and not v) or len(v) > limit or "\x00" in v:
            raise ValueError(f"bad {key}")
        return v

    def kind(item):
        v = text(item, "type", 60, True)
        if not TYPE_RE.match(v):
            raise ValueError("bad type")
        return v

    def number(item, key, required=False):
        v = item.get(key)
        if v is None and not required:
            return None
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not -1e15 < v < 1e15:
            raise ValueError(f"bad {key}")
        return float(v)

    def stamp(item, key, required=False):
        v = text(item, key, 40, required)
        return None if v is None else parse_time(v)

    samples = []
    for s in lists[0]:
        data = s.get("data") or {}
        if not isinstance(data, dict) or "\\u0000" in json.dumps(data):
            raise ValueError("bad data")
        samples.append({"type": kind(s), "uid": text(s, "uid", 200, True), "start_ts": stamp(s, "start", True),
                        "end_ts": stamp(s, "end"), "value": number(s, "value"), "unit": text(s, "unit", 30),
                        "device": text(s, "device", 100), "data": data})
    deleted = [{"type": kind(d), "uid": text(d, "uid", 200, True)} for d in lists[1]]
    daily = [{"date": dt.date.fromisoformat(text(d, "date", 10, True)), "metric": text(d, "metric", 100, True),
              "value": number(d, "value", True)} for d in lists[2]]
    return samples, deleted, daily


# ---------- OwnTracks ----------
def owntracks(payload: dict) -> dict | None:
    """One OwnTracks HTTP message -> location row, or None for non-location messages."""
    if payload.get("_type") != "location":
        return None
    lat, lon, tst = payload.get("lat"), payload.get("lon"), payload.get("tst")
    if not all(isinstance(v, (int, float)) for v in (lat, lon, tst)) or not valid(lat, lon):
        return None

    def num(key):
        v = payload.get(key)
        return v if isinstance(v, (int, float)) else None

    vel = num("vel")  # km/h
    batt = num("batt")
    return {
        "ts": dt.datetime.fromtimestamp(tst, dt.timezone.utc), "lat": lat, "lon": lon,
        "accuracy_m": num("acc"), "altitude_m": num("alt"),
        "speed_mps": vel / 3.6 if vel is not None and vel >= 0 else None,
        "battery_pct": int(batt) if batt is not None and 0 <= batt <= 100 else None,
    }


# ---------- archives ----------
MAX_MEMBER_BYTES = 512 * 1024 * 1024  # one file inside an export, after unpacking
MAX_RATIO = 200                       # unpacked / packed: above this it is a zip bomb, not an export


def read_member(zf: zipfile.ZipFile, member: str | zipfile.ZipInfo, limit: int = MAX_MEMBER_BYTES) -> bytes:
    """`zf.read` with limits: refuses a member that unpacks past `limit` bytes or compresses suspiciously well.
    Raises ValueError. (The size in the header is what zipfile enforces while reading, so checking it is enough.)"""
    info = member if isinstance(member, zipfile.ZipInfo) else zf.getinfo(member)
    if info.file_size > limit:
        raise ValueError(f"{info.filename}: {info.file_size // 2**20} MB unpacked is over the {limit // 2**20} MB limit")
    if info.file_size > 1024 * 1024 and info.file_size > MAX_RATIO * max(info.compress_size, 1):
        raise ValueError(f"{info.filename}: compression ratio is implausibly high")
    return zf.read(info)
