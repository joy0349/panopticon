#!/usr/bin/env python3
"""Copies documents attached to mail into an outbox for Paperless, run hourly as `collector` by
panopticon-maildocs.service. Reads the Proton maildir and imported Gmail exports; spam and trash are
skipped. api/maildocs.py (as `portal`) then sends what is waiting. Mail is only read. Prints counts only.

Documents only (PDF and office files): pictures in mail are mostly logos and signatures."""
from __future__ import annotations

import datetime as dt
import email
import email.parser
import email.policy
import hashlib
import os
import pathlib
import sys
import tarfile
import zipfile

import takeout

UTC = dt.timezone.utc
TYPES = ("pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "ppsx", "odt", "ods", "odp", "odg", "rtf")
MOST = 100 * 1024**2
MAILDIR = pathlib.Path(os.environ.get("MAILDIR_ROOT", "/srv/personal-data/bronze/proton-mail/maildir"))
OUTBOX = pathlib.Path(os.environ.get("MAILDOCS_OUTBOX", "/srv/local/maildocs"))


def documents(raw: bytes):
    """(name, extension, bytes) of every document attached to one message."""
    low = raw.lower()
    if b"filename" not in low and b"application/" not in low:
        return
    try:
        parts = [p for p in email.message_from_bytes(raw, policy=email.policy.default).walk() if not p.is_multipart()]
    except Exception:
        return
    for part in parts:
        try:
            name = part.get_filename() or ""
        except Exception:
            name = ""
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if ext not in TYPES:
            if part.get_content_type() != "application/pdf":
                continue
            ext, name = "pdf", (name or "attachment") + ".pdf"
        try:
            data = part.get_payload(decode=True)
        except Exception:
            continue
        if data:
            yield " ".join("".join(c if c.isprintable() else " " for c in name).split())[-200:], ext, data


def message_id(raw: bytes) -> str:
    end = raw.find(b"\n\n")
    head = email.parser.BytesHeaderParser(policy=email.policy.compat32).parsebytes(raw[: end + 2 if end > 0 else 65536])
    return str(head.get("Message-ID", "")).strip().strip("<>")


def keep(conn, raw: bytes, source: str, account: str, counts: dict) -> None:
    found = list(documents(raw))
    if not found:
        return
    meta = takeout.mail_message(raw, dt.datetime.now(UTC))
    if meta is None or meta["is_spam"] or meta["is_trash"]:
        return
    for name, ext, data in found:
        sha = hashlib.sha256(data).hexdigest()
        if conn.execute("select 1 from mail_documents where sha256 = %s", (sha,)).fetchone():
            counts["seen before"] += 1
            continue
        big = len(data) > MOST
        if not big:
            part = OUTBOX / f"{sha}.part"
            part.write_bytes(data)
            os.chmod(part, 0o640)
            part.rename(OUTBOX / f"{sha}.{ext}")
        conn.execute(
            "insert into mail_documents (sha256, name, ext, size, source, account, message_id, sent_at, from_addr, subject, status) "
            "values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) on conflict (sha256) do nothing",
            (sha, name, ext, len(data), source, account, meta["message_id"], meta["ts"], meta["from_addr"],
             (meta["subject"] or "")[:500], "too large" if big else "waiting"))
        counts["too large" if big else "new"] += 1


def seen(conn, key: str) -> None:
    conn.execute("insert into mail_documents_read (key) values (%s) on conflict do nothing", (key,))


def proton(conn, done: set, counts: dict) -> None:
    if not MAILDIR.is_dir():
        print("no Proton mail here")
        return
    # "All Mail" also holds what is in Spam and Trash
    unwanted = set()
    for folder in ("Spam", "Trash"):
        for path in (MAILDIR / folder).glob("[cn][ue][rw]/*"):
            with open(path, "rb") as fh:
                unwanted.add(message_id(fh.read(65536)))
    unwanted.discard("")
    for folder in ("All Mail", "Sent"):
        for path in (MAILDIR / folder).glob("[cn][ue][rw]/*"):
            key = f"proton:{folder}/{path.name.split(':')[0]}"
            if key in done:
                continue
            raw = path.read_bytes()
            if message_id(raw) in unwanted:
                continue
            keep(conn, raw, "proton", "", counts)
            seen(conn, key)


def exported(path: str, kind: str):
    """Every message of an export, whatever it is packed in."""
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as zf:
            for name in zf.namelist():
                if name.lower().endswith(".mbox"):
                    with zf.open(name) as fh:
                        yield from takeout.split_mbox(fh)
    elif kind == "mbox":
        with open(path, "rb") as fh:
            yield from takeout.split_mbox(fh)
    else:
        with tarfile.open(path, mode="r|*") as tf:
            for info in tf:
                if info.isfile() and info.name.lower().endswith(".mbox"):
                    yield from takeout.split_mbox(tf.extractfile(info))


def gmail(conn, done: set, counts: dict) -> None:
    rows = conn.execute("select id, sha256, stored_path, kind, account from manifest "
                        "where status = 'imported' and kind in ('google-takeout', 'mbox') order by id").fetchall()
    for number, sha, path, kind, account in rows:
        key = f"export:{sha}"
        if key in done:
            continue
        try:
            for raw in exported(path, kind):
                keep(conn, raw, "gmail", account or "", counts)
        except (OSError, zipfile.BadZipFile, tarfile.TarError) as exc:
            counts["unreadable exports"] += 1
            print(f"export {number}: {type(exc).__name__}", file=sys.stderr)
            continue
        seen(conn, key)


def main() -> int:
    import psycopg

    takeout.MAX_MESSAGE = 150 << 20  # whole messages: the attachments are the point
    counts = {"new": 0, "seen before": 0, "too large": 0, "unreadable exports": 0}
    with psycopg.connect(os.environ.get("PG_DSN", "dbname=panopticon"), autocommit=True) as conn:
        done = {r[0] for r in conn.execute("select key from mail_documents_read").fetchall()}
        proton(conn, done, counts)
        gmail(conn, done, counts)
    print(", ".join(f"{k}: {v}" for k, v in counts.items()))
    return 1 if counts["unreadable exports"] else 0


if __name__ == "__main__":
    sys.exit(main())
