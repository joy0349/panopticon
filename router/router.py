#!/usr/bin/env python3
"""Panopticon inbox router, run as `collector`.

Takes finished uploads from bronze/inbox/complete/, hashes them, recognises the export
type, files them immutably under bronze/uploads/<kind>/<YYYY-MM>/ and records each one in
the `manifest` table (database `panopticon`). Importers (Phase 1) pick up `filed` rows.
Identical content already on file is recorded as `duplicate` and the extra copy removed.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import pathlib
import sys
import tarfile
import time
import zipfile

import psycopg

ROOT = pathlib.Path(os.environ.get("BRONZE", "/srv/personal-data/bronze"))
DONE = ROOT / "inbox" / "complete"
STORE = ROOT / "uploads"
PG_DSN = os.environ.get("PG_DSN", "dbname=panopticon")

# substring of an archive member path -> kind (first match wins)
ZIP_RULES = [
    ("Takeout/", "google-takeout"),
    ("your_facebook_activity/", "meta-facebook"),
    ("your_instagram_activity/", "meta-instagram"),
    ("com.samsung.shealth", "samsung-health"),
    ("com.samsung.health", "samsung-health"),
    ("Spotify Extended Streaming History", "spotify"),
    ("StreamingHistory", "spotify"),
    ("messages/index.json", "discord"),
    ("Messages/index.json", "discord"),
    ("Telegram Desktop", "telegram"),
    ("result.json", "telegram"),
]
UNKNOWN = {"zip-unknown", "tar-unknown", "csv-unknown", "json-unknown", "unknown"}


def sha256(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(8 << 20), b""):
            h.update(block)
    return h.hexdigest()


def is_linkedin(members: list[str]) -> bool:
    """LinkedIn's basic archive is flat CSV files: Connections.csv beside Profile.csv or messages.csv.
    Checked after ZIP_RULES, so a bigger export that happens to hold such a file keeps its own kind."""
    names = {m.rsplit("/", 1)[-1].lower() for m in members}
    return "connections.csv" in names and bool(names & {"profile.csv", "messages.csv"})


def is_amazon(members: list[str]) -> bool:
    """Amazon's "Request My Data" archive keeps the orders in `Retail.OrderHistory.*.csv` (any folder). Checked after
    ZIP_RULES, so a Takeout that happens to hold such a file keeps its own kind."""
    return any("retail.orderhistory" in m.lower() or m.rsplit("/", 1)[-1].lower() == "order history.csv" for m in members)


def is_hinge(members: list[str]) -> bool:
    """Hinge's "Download my data" archive: one folder per record type, each with a CSV of the same name. The profile
    history plus a likes, skips or chat file. Checked after ZIP_RULES, so a bigger export keeps its own kind."""
    names = {m.rsplit("/", 1)[-1].lower() for m in members}
    return "user_history.csv" in names and bool(names & {"match_likes.csv", "match_skips.csv", "chat_message.csv"})


def is_amazon_report(head: bytes) -> bool:
    """The older single-file "Order History Report" CSV: Order ID and Order Date beside a Title or Product Name column."""
    first = head.decode("utf-8-sig", "replace").splitlines()[:1]
    cols = {c.strip().strip('"').lower() for c in (first[0] if first else "").split(",")}
    return {"order id", "order date"} <= cols and bool(cols & {"title", "product name"})


def classify(path: pathlib.Path) -> str:
    name = path.name.lower()
    # before the ZIP test: a data file ending in an attached ZIP would pass it
    with path.open("rb") as fh:
        if fh.read(4) == b"!BDN" or name.endswith(".pst"):
            return "outlook-pst"
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as zf:
            members = zf.namelist()[:20000]
        for needle, kind in ZIP_RULES:
            if any(needle in m for m in members):
                return kind
        if is_linkedin(members):
            return "linkedin"
        if is_amazon(members):
            return "amazon"
        if is_hinge(members):
            return "hinge"
        return "zip-unknown"
    if name.endswith((".tgz", ".tar.gz", ".tar")):
        # a gzip tar has no index; reading a 50 GB part just to list it is too slow
        if "takeout" in name:
            return "google-takeout"
        return "tar-unknown" if tarfile.is_tarfile(path) else "unknown"
    with path.open("rb") as fh:
        head = fh.read(8192)
    if b"<smses" in head:
        return "sms-backup"
    if b"<calls" in head:
        return "call-log"
    if head.lstrip().startswith(b"{") and (
        b'"semanticSegments"' in head or b'"rawSignals"' in head or (b'"locations"' in head and b'"latitudeE7"' in head)
    ):
        return "google-timeline"
    if head.lstrip().startswith(b"BEGIN:VCALENDAR") or name.endswith(".ics"):
        return "calendar"
    if head.lstrip().startswith(b"BEGIN:VCARD") or name.endswith(".vcf"):
        return "contacts"
    if head.startswith(b"%PDF"):
        return "document"
    if head.startswith(b"From ") or name.endswith(".mbox"):
        return "mbox"
    if b"<gpx" in head:
        return "gpx-location"
    if name.endswith(".csv"):
        return "amazon" if is_amazon_report(head) else "csv-unknown"
    if name.endswith(".json"):
        return "json-unknown"
    if head[:3] == b"\xff\xd8\xff" or head[4:12] in (b"ftypheic", b"ftypmif1") or head[:8] == b"\x89PNG\r\n\x1a\n":
        return "image"
    return "unknown"


def sweep() -> int:
    """One pass over complete/. Returns the number of files that failed."""
    # a metadata file whose upload never arrived (crash between the two renames)
    for side in DONE.glob("*.upload.json"):
        stale = time.time() - side.stat().st_mtime > 600
        if stale and not side.with_name(side.name[: -len(".upload.json")]).exists():
            side.rename(DONE.parent / "failed" / side.name)
    files = sorted(p for p in DONE.iterdir() if p.is_file() and not p.name.endswith(".upload.json"))
    if not files:
        return 0
    with psycopg.connect(PG_DSN, autocommit=True) as conn:
        return sum(file_one(conn, path) for path in files)


def file_one(conn, path: pathlib.Path) -> int:
    """File one finished upload; the manifest row and the move commit together. 1 = failed."""
    side = path.with_name(path.name + ".upload.json")
    meta = json.loads(side.read_text()) if side.exists() else {}
    original = meta.get("filename") or path.name.split("__", 1)[-1]
    try:
        size = path.stat().st_size
        digest = sha256(path)
        dup = conn.execute(
            "select stored_path from manifest where sha256=%s and status<>'duplicate' limit 1", (digest,)
        ).fetchone()
        if dup:
            kind, status, stored, detail, dest = "duplicate", "duplicate", dup[0], "same content already on file", None
        else:
            kind = classify(path)
            status = "needs_parser" if kind in UNKNOWN else "filed"
            dest_dir = STORE / kind / dt.date.today().strftime("%Y-%m")
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = dest_dir / f"{digest[:12]}__{original}"
            stored, detail = str(dest), None
        with conn.transaction():
            conn.execute(
                "insert into manifest (sha256, original_name, size_bytes, kind, status, stored_path, uploaded_by, detail,"
                " account) values (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (digest, original, size, kind, status, stored, meta.get("uploaded_by"), detail, meta.get("account")),
            )
            if dest is None:
                path.unlink()
            else:
                path.rename(dest)  # a failure here rolls the row back
    except Exception as exc:  # park it so the router does not loop on it
        print(f"error        {original}: {exc}", file=sys.stderr)
        for p in (path, side):
            if p.exists():
                p.rename(DONE.parent / "failed" / p.name)
        return 1
    # committed: from here on nothing may count as a failure
    side.unlink(missing_ok=True)
    print(f"{status:12} {kind:16} {original}")
    return 0


def main() -> int:
    """Sweep until a pass finds nothing new (uploads can finish while we run)."""
    errors = 0
    while True:
        errors += sweep()
        time.sleep(1)
        if not any(p.is_file() and not p.name.endswith(".upload.json") for p in DONE.iterdir()):
            break
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
