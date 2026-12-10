"""Outlook data files (.pst): `readpst` (Debian package pst-utils) writes one .eml per message into a
scratch folder, and the mail parser of the Takeout importer reads them. No database here.

Which messages were sent is told by the folder (Sent Items) or by the sender being the file's owner;
Deleted Items count as trash and Junk as spam; drafts and unsent mail are left out. Contacts,
calendar and tasks in the file are not read, and attachments are only counted."""
from __future__ import annotations

import datetime as dt
import email.header
import email.parser
import email.policy
import email.utils
import os
import pathlib
import shutil
import subprocess
import tempfile
from collections.abc import Iterator

import parsers
import takeout

SCRATCH = os.environ.get("PST_SCRATCH", "/srv/local/scratch")  # encrypted iSCSI volume (the router unit may write here); /tmp is memory, /var/tmp is the unencrypted rootfs
SENT = {"sent items", "sent", "sent mail", "sent messages"}
TRASH = {"deleted items", "trash", "deleted messages"}
SPAM = {"junk e-mail", "junk email", "junk", "spam", "bulk mail"}
UNSENT = {"drafts", "outbox"}


def extract(path: str, out: str) -> None:
    """Every email of the file as <out>/<folder>/.../<n>.eml. An argument list, never a shell:
    the file name comes from an upload."""
    if not shutil.which("readpst"):
        raise RuntimeError("readpst is not installed (apt install pst-utils); then set this upload to filed again")
    # -j0: its parallel mode loses messages and sometimes crashes (a different count every run)
    done = subprocess.run(["readpst", "-j0", "-e", "-b", "-q", "-te", "-o", out, str(path)],
                          capture_output=True, text=True, errors="replace")
    if done.returncode:
        raise RuntimeError(f"readpst failed ({done.returncode}): {' '.join((done.stdout + done.stderr).split())[-200:]}")


def shown(folder: tuple, top: str | None) -> list[str]:
    """The folder path without the one folder everything sits in (the data file's own name)."""
    return list(folder[1:] if top and len(folder) > 1 and folder[0] == top else folder)


def only_top(root: pathlib.Path) -> str | None:
    inside = list(root.iterdir())
    return inside[0].name if len(inside) == 1 and inside[0].is_dir() else None


def has(folder: list[str], names: set) -> bool:
    return any(part.strip().lower() in names for part in folder)


def messages(root: pathlib.Path) -> dict[tuple, list[pathlib.Path]]:
    """{folder: its message files}, in a stable order."""
    out: dict = {}
    for file in sorted(root.rglob("*.eml")):
        out.setdefault(file.parent.relative_to(root).parts, []).append(file)
    return out


def read(file: pathlib.Path) -> bytes:
    with open(file, "rb") as fh:
        return fh.read(takeout.MAX_MESSAGE)


def headers(raw: bytes):
    return email.parser.BytesHeaderParser(policy=email.policy.compat32).parsebytes(raw)


def decoded(value) -> str:
    try:
        return str(email.header.make_header(email.header.decode_header(str(value or ""))))
    except Exception:
        return str(value or "")


def plain(name: str) -> str:
    return " ".join(name.split()).strip(" '\"").lower()


def address_book(found: dict) -> dict[str, str]:
    """{display name: address} from the senders in the file, only where the name has one address."""
    seen: dict[str, set] = {}
    for files in found.values():
        for file in files:
            for name, address in email.utils.getaddresses([str(headers(read(file)).get("From") or "")]):
                name = plain(decoded(name))
                if name and "@" in address and "@" not in name:
                    seen.setdefault(name, set()).add(address.strip().lower())
    return {name: next(iter(found_)) for name, found_ in seen.items() if len(found_) == 1}


def recipients(raw: bytes, book: dict[str, str]) -> list[str]:
    """Addresses for a To line that holds names only. Several names are split at ";" alone:
    a comma is usually part of one name ("Last, First")."""
    line = decoded(headers(raw).get("To"))
    names = [plain(line)] if plain(line) in book else [plain(n) for n in line.split(";")]
    return list(dict.fromkeys(book[n] for n in names if n in book))


def owner_of(found: dict[tuple, list[pathlib.Path]], limit: int = 2000) -> str | None:
    """The address most mail in the sent folders is from; None when that is not clear."""
    now = dt.datetime.now(takeout.UTC)
    votes: dict[str, int] = {}
    files = [f for folder, group in found.items() if has(list(folder), SENT) for f in group]
    for file in files[:limit]:
        row = takeout.mail_message(read(file), now)
        if row and row["from_addr"]:
            votes[row["from_addr"]] = votes.get(row["from_addr"], 0) + 1
    return takeout._majority(votes)


def owner(path: str, scratch: str | None = None) -> str | None:
    """Whose file this is. It unpacks the file for this alone; export() unpacks it again."""
    with Extracted(path, scratch) as root:
        return owner_of(messages(root))


class Extracted:
    """The file unpacked into a scratch folder that is removed afterwards: it is plaintext mail."""

    def __init__(self, path: str, scratch: str | None = None):
        self.path, self.scratch = path, scratch or (SCRATCH if pathlib.Path(SCRATCH).is_dir() else None)

    def __enter__(self) -> pathlib.Path:
        size = pathlib.Path(self.path).stat().st_size
        free = shutil.disk_usage(self.scratch or tempfile.gettempdir()).free
        if free < size * 3 // 2 + (1 << 30):
            raise RuntimeError(f"not enough scratch space: {free >> 30} GB free for a {size >> 30} GB file")
        self.dir = tempfile.mkdtemp(prefix="pst-", dir=self.scratch)
        try:
            extract(self.path, self.dir)
        except BaseException:
            shutil.rmtree(self.dir, ignore_errors=True)
            raise
        return pathlib.Path(self.dir)

    def __exit__(self, *exc) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)


def row_of(raw: bytes, folder: list[str], account: str, now: dt.datetime, label: list[str],
           book: dict[str, str] | None = None) -> dict | None:
    row = takeout.mail_message(raw, now)
    if row is None:
        return None
    if row["message_id"].startswith("sha256:"):
        # readpst makes up new MIME boundaries each run, so a hash of the file would not repeat
        made = "pst:" + parsers.dedupe_key("pst", int(row["ts"].timestamp()), row["from_addr"],
                                           ",".join(row["to_addrs"]), row["subject"], row["body"]).hex()
        if row["thread_id"] == row["message_id"]:
            row["thread_id"] = made
        row["message_id"] = made
    sent = has(folder, SENT) or bool(account) and row["from_addr"] == account.lower()
    if sent and account and not row["from_addr"]:  # Exchange keeps no internet address on sent copies
        row["from_addr"] = account.lower()  # after the id above, which must not change with it
    if sent and not row["to_addrs"] and book:  # after the id above, like the sender
        row["to_addrs"] = recipients(raw, book)
    row.update(source="outlook", direction="sent" if sent else "received", labels=[takeout.clean(p, 200) for p in label],
               is_trash=has(folder, TRASH), is_spam=has(folder, SPAM))
    return row


def export(path: str, name: str, scratch: str | None = None) -> Iterator[tuple]:
    """(label, parse) per mail folder, then (None, what was left out)."""
    with Extracted(path, scratch) as root:
        found, top = messages(root), only_top(root)
        if not found:
            raise RuntimeError("no email found in this file")
        account = owner_of(found) or ""
        book = address_book(found)
        unsent = 0
        # Sent folders first: the first copy of a message is the one kept, and only that one says "sent"
        for folder, files in sorted(found.items(), key=lambda kv: not has(list(kv[0]), SENT)):
            if has(list(folder), UNSENT):
                unsent += len(files)
                continue

            def parse(folder=list(folder), label=shown(folder, top), files=files):
                now = dt.datetime.now(takeout.UTC)
                skipped = 0
                for file in files:
                    row = row_of(read(file), folder, account, now, label, book)
                    if row:
                        yield "email", row
                    else:
                        skipped += 1
                if skipped:
                    yield "skipped", {"what": "mail messages without a usable date", "count": skipped}

            yield "/".join(shown(folder, top)) or name, parse
        left = "contacts, calendar, tasks and attachment contents"
        yield None, f"not imported: {left}" + (f", {unsent:,} drafts or unsent messages" if unsent else "")
