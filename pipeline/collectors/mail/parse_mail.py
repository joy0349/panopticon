#!/usr/bin/env python3
"""Incrementally parse new Maildir files into staged Parquet parts.

Reads <root>/maildir/<folder>/{cur,new}; writes <root>/parsed/part-*.parquet.
A message file is parsed once: files already present in a part are skipped.
"""
import argparse
import datetime as dt
import email
import email.policy
import glob
import hashlib
import os
import re
import sys
from email.utils import getaddresses, parsedate_to_datetime
from html.parser import HTMLParser

import pyarrow as pa
import pyarrow.parquet as pq

SCHEMA = pa.schema([
    ("file_key", pa.string()), ("folder", pa.string()), ("message_id", pa.string()),
    ("thread_id", pa.string()), ("in_reply_to", pa.string()), ("subject", pa.string()),
    ("from_addr", pa.string()), ("from_name", pa.string()),
    ("to_addrs", pa.list_(pa.string())), ("cc_addrs", pa.list_(pa.string())),
    ("sent_at", pa.timestamp("us", tz="UTC")), ("sent_at_is_arrival", pa.bool_()),
    ("is_list_mail", pa.bool_()), ("attachment_count", pa.int32()),
    ("size_bytes", pa.int64()), ("body_text", pa.string()),
    ("parse_error", pa.string()), ("parsed_at", pa.timestamp("us", tz="UTC")),
])
MAX_BODY = 100_000


class _Text(HTMLParser):
    SKIP = {"script", "style", "head", "title", "blockquote"}
    BREAK = {"p", "br", "div", "tr", "li", "h1", "h2", "h3", "h4"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.depth = [], 0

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


def html_to_text(html):
    p = _Text()
    p.feed(html)
    p.close()
    return "".join(p.out)


def strip_quotes_and_signature(text):
    kept = []
    for line in text.replace("\r\n", "\n").split("\n"):
        s = line.rstrip()
        if s == "--" or re.match(r"^On .{5,200} wrote:$", s) or s.startswith("-----Original Message-----"):
            break
        if s.startswith(">"):
            continue
        kept.append(re.sub(r"[ \t\u00a0]+", " ", s).strip())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()


def clean(value):
    """Headers can carry surrogate escapes from bad bytes; Parquet needs valid UTF-8."""
    if value is None:
        return None
    return str(value).encode("utf-8", "replace").decode("utf-8").replace("\x00", "")


def header(msg, name):
    try:
        v = msg[name]
        return clean(v) if v is not None else None
    except Exception:
        raw = next((v for k, v in msg.raw_items() if k.lower() == name.lower()), None)
        return clean(raw)


def addresses(msg, name):
    value = header(msg, name)
    if not value:
        return []
    return [(clean(n), a.strip().lower()) for n, a in getaddresses([value]) if "@" in a]


def message_ids(value):
    return re.findall(r"<([^<>\s]+)>", value or "")


def parse(path, folder, key, now):
    with open(path, "rb") as fh:
        raw = fh.read()
    row = {name: None for name in SCHEMA.names}
    row.update(file_key=key, folder=folder, size_bytes=len(raw), parsed_at=now,
               to_addrs=[], cc_addrs=[], attachment_count=0, is_list_mail=False)
    # mbsync CopyArrivalDate stores the server's INTERNALDATE as the file mtime
    arrival = dt.datetime.fromtimestamp(os.path.getmtime(path), dt.timezone.utc)
    row.update(sent_at=arrival, sent_at_is_arrival=True)
    row["message_id"] = "sha256:" + hashlib.sha256(raw).hexdigest()
    try:
        msg = email.message_from_bytes(raw, policy=email.policy.default)
        ids = message_ids(header(msg, "Message-ID"))
        if ids:
            row["message_id"] = ids[0]
        refs = message_ids(header(msg, "References"))
        reply = message_ids(header(msg, "In-Reply-To"))
        row["in_reply_to"] = reply[0] if reply else None
        row["thread_id"] = (refs or reply or [row["message_id"]])[0]
        row["subject"] = header(msg, "Subject")
        sender = addresses(msg, "From")
        if sender:
            row["from_name"], row["from_addr"] = sender[0][0] or None, sender[0][1]
        row["to_addrs"] = [a for _, a in addresses(msg, "To")]
        row["cc_addrs"] = [a for _, a in addresses(msg, "Cc")]
        row["is_list_mail"] = any(k.lower() == "list-unsubscribe" for k in msg.keys())
        try:
            d = parsedate_to_datetime(header(msg, "Date"))
            if d.tzinfo is None:
                d = d.replace(tzinfo=dt.timezone.utc)
            d = d.astimezone(dt.timezone.utc)
            if dt.datetime(1990, 1, 1, tzinfo=dt.timezone.utc) <= d <= now + dt.timedelta(days=2):
                row.update(sent_at=d, sent_at_is_arrival=False)
        except Exception:
            pass
        row["attachment_count"] = sum(1 for p in msg.walk() if p.get_content_disposition() == "attachment")
        body = msg.get_body(preferencelist=("plain", "html"))
        if body is not None:
            content = body.get_content()
            if body.get_content_subtype() == "html":
                content = html_to_text(content)
            row["body_text"] = clean(strip_quotes_and_signature(content))[:MAX_BODY]
    except Exception as exc:  # keep the row; one broken message must not stop the run
        row["parse_error"] = f"{type(exc).__name__}: {clean(exc)}"[:300]
        row["thread_id"] = row["thread_id"] or row["message_id"]
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root", nargs="?", default="/srv/personal-data/bronze/proton-mail")
    ap.add_argument("--batch", type=int, default=2000)
    args = ap.parse_args()
    maildir, out = os.path.join(args.root, "maildir"), os.path.join(args.root, "parsed")
    os.makedirs(out, mode=0o750, exist_ok=True)
    seen = set()
    for part in glob.glob(os.path.join(out, "part-*.parquet")):
        t = pq.read_table(part, columns=["folder", "file_key"])
        seen.update(zip(t.column("folder").to_pylist(), t.column("file_key").to_pylist()))
    todo = []
    for folder in sorted(os.listdir(maildir)):
        for sub in ("cur", "new"):
            d = os.path.join(maildir, folder, sub)
            if os.path.isdir(d):
                for name in sorted(os.listdir(d)):
                    key = name.split(":")[0]
                    if (folder, key) not in seen:
                        seen.add((folder, key))
                        todo.append((os.path.join(d, name), folder, key))
    now = dt.datetime.now(dt.timezone.utc)
    stamp, errors = now.strftime("%Y%m%dT%H%M%S%f"), 0
    for i in range(0, len(todo), args.batch):
        rows = [parse(*item, now) for item in todo[i:i + args.batch]]
        errors += sum(1 for r in rows if r["parse_error"])
        final = os.path.join(out, f"part-{stamp}-{i // args.batch:04d}.parquet")
        pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMA), final + ".tmp", compression="zstd")
        os.chmod(final + ".tmp", 0o640)
        os.replace(final + ".tmp", final)
    print(f"parsed {len(todo)} new message files, {errors} with parse errors")


if __name__ == "__main__":
    sys.exit(main())
