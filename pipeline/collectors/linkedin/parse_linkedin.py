#!/usr/bin/env python3
"""Parse a LinkedIn data export (ZIP or extracted folder) into staged Parquet parts.

Writes <root>/parsed/<table>/part-<export sha256[:12]>.parquet for: connections, messages,
positions, education. An export already parsed (same content hash + PARSER_VERSION) is skipped;
bump PARSER_VERSION to re-derive. CSVs without a parser are listed on stdout ("needs a parser").
Prints counts only, never row content.
"""
import argparse
import csv
import datetime as dt
import hashlib
import io
import os
import re
import sys
import zipfile

import pyarrow as pa
import pyarrow.parquet as pq

PARSER_VERSION = 1
TS = pa.timestamp("us", tz="UTC")
S = pa.string()

# table -> (CSV file names, schema, row builder name)
SCHEMAS = {
    "connections": pa.schema([("first_name", S), ("last_name", S), ("profile_url", S), ("handle", S),
                              ("email", S), ("company", S), ("position", S), ("connected_on", pa.date32())]),
    "messages": pa.schema([("conversation_id", S), ("conversation_title", S), ("from_name", S),
                           ("from_handle", S), ("to_names", S), ("to_handles", pa.list_(S)),
                           ("sent_at", TS), ("subject", S), ("content", S), ("folder", S),
                           ("attachment_count", pa.int32())]),
    "positions": pa.schema([("company", S), ("title", S), ("description", S), ("location", S),
                            ("started_on", pa.date32()), ("finished_on", pa.date32())]),
    "education": pa.schema([("school", S), ("degree", S), ("notes", S),
                            ("started_on", pa.date32()), ("finished_on", pa.date32())]),
}
FILES = {"connections.csv": "connections", "messages.csv": "messages",
         "positions.csv": "positions", "education.csv": "education"}
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def handle(url):
    """linkedin.com/in/<handle> -> lowercase handle; this is the identity-crosswalk identifier."""
    m = re.search(r"linkedin\.com/in/([^/?#\s]+)", url or "", re.I)
    return m.group(1).lower() if m else None


def handles(urls):
    return [h for h in (handle(u) for u in re.split(r"[,\s]+", urls or "")) if h]


def parse_date(value):
    """'05 Mar 2021', 'Mar 2021', '2021', '2021-03-05' -> date (missing month/day = 1); else None."""
    v = (value or "").strip()
    if m := re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})(?:[ T].*)?", v):
        y, mo, d = map(int, m.groups())
    elif m := re.fullmatch(r"(?:(\d{1,2})\s+)?([A-Za-z]{3})[A-Za-z]*\s+(\d{4})", v):
        d, mo, y = int(m.group(1) or 1), MONTHS.get(m.group(2).lower()), int(m.group(3))
    elif m := re.fullmatch(r"(\d{4})", v):
        y, mo, d = int(m.group(1)), 1, 1
    else:
        return None
    try:
        return dt.date(y, mo, d)
    except (TypeError, ValueError):
        return None


def parse_ts(value):
    v = (value or "").strip().removesuffix(" UTC").removesuffix("Z")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return dt.datetime.strptime(v, fmt).replace(tzinfo=dt.timezone.utc)
        except ValueError:
            pass
    return None


def text(value):
    v = (value or "").replace("\x00", "").strip()
    return v or None


def read_csv(raw):
    """Decode and skip any preamble ("Notes:" blocks) before the header row. Returns dict rows
    keyed by lowercased, stripped header names."""
    lines = raw.decode("utf-8-sig", "replace").splitlines(keepends=True)
    # header = first line whose parsed row has >= 3 cells and is followed by data or EOF
    start = next((i for i, ln in enumerate(lines) if len(next(csv.reader([ln]), [])) >= 3), len(lines))
    for row in csv.DictReader(io.StringIO("".join(lines[start:]))):
        yield {(k or "").strip().lower(): (v or "") for k, v in row.items() if k}


def build_connection(r):
    url = text(r.get("url"))
    return dict(first_name=text(r.get("first name")), last_name=text(r.get("last name")),
                profile_url=url, handle=handle(url), email=(text(r.get("email address")) or "").lower() or None,
                company=text(r.get("company")), position=text(r.get("position")),
                connected_on=parse_date(r.get("connected on")))


def build_message(r):
    att = text(r.get("attachments"))
    return dict(conversation_id=text(r.get("conversation id")), conversation_title=text(r.get("conversation title")),
                from_name=text(r.get("from")), from_handle=handle(r.get("sender profile url")),
                to_names=text(r.get("to")), to_handles=handles(r.get("recipient profile urls")),
                sent_at=parse_ts(r.get("date")), subject=text(r.get("subject")), content=text(r.get("content")),
                folder=text(r.get("folder")), attachment_count=len(att.split(",")) if att else 0)


def build_position(r):
    return dict(company=text(r.get("company name")), title=text(r.get("title")),
                description=text(r.get("description")), location=text(r.get("location")),
                started_on=parse_date(r.get("started on")), finished_on=parse_date(r.get("finished on")))


def build_education(r):
    return dict(school=text(r.get("school name")), degree=text(r.get("degree name")), notes=text(r.get("notes")),
                started_on=parse_date(r.get("start date")), finished_on=parse_date(r.get("end date")))


BUILDERS = {"connections": build_connection, "messages": build_message,
            "positions": build_position, "education": build_education}


def load_export(path):
    """Return {lowercase base file name: bytes} for every CSV in a ZIP or directory."""
    files = {}
    if os.path.isdir(path):
        for base, _, names in os.walk(path):
            for n in names:
                if n.lower().endswith(".csv"):
                    with open(os.path.join(base, n), "rb") as fh:
                        files[n.lower()] = fh.read()
    else:
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                if info.filename.lower().endswith(".csv") and not info.is_dir():
                    files[os.path.basename(info.filename).lower()] = z.read(info)
    return files


def export_hash(files):
    h = hashlib.sha256()
    for name in sorted(files):
        h.update(name.encode() + b"\0" + hashlib.sha256(files[name]).digest())
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("export", help="LinkedIn export .zip or extracted folder")
    ap.add_argument("root", nargs="?", default="/srv/personal-data/bronze/linkedin")
    args = ap.parse_args()
    files = load_export(args.export)
    if not files:
        sys.exit("no CSV files found in export")
    tag = f"{export_hash(files)[:12]}-v{PARSER_VERSION}"
    counts, skipped = {}, 0
    for name, table in FILES.items():
        if name not in files:
            continue
        out = os.path.join(args.root, "parsed", table)
        final = os.path.join(out, f"part-{tag}.parquet")
        if os.path.exists(final):
            skipped += 1
            continue
        rows = [BUILDERS[table](r) for r in read_csv(files[name])]
        os.makedirs(out, mode=0o750, exist_ok=True)
        pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMAS[table]), final + ".tmp", compression="zstd")
        os.chmod(final + ".tmp", 0o640)
        os.replace(final + ".tmp", final)
        counts[table] = len(rows)
    unparsed = sorted(n for n in files if n not in FILES)
    print("parsed " + (", ".join(f"{t}={n}" for t, n in counts.items()) or "nothing new")
          + f"; {skipped} tables already parsed; needs a parser: {len(unparsed)} files"
          + (f" ({', '.join(unparsed)})" if unparsed else ""))


if __name__ == "__main__":
    main()
