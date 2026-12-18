#!/usr/bin/env python3
"""Takes scheduled Instagram exports out of Dropbox, run as `collector` by
panopticon-drive.service.

1. copy new, settled exports into the upload inbox, where the router files them like any upload.
   Meta delivers an export to Dropbox as a folder `instagram-<user>-<date>-<code>/` of loose files,
   added over a while; once the folder has stopped changing it is zipped. A ready-made
   `instagram-*.zip` is taken as it is;
2. once the router's manifest says that exact content was imported, and the filed copy is on
   disk, delete the Dropbox copy (Dropbox keeps deleted files recoverable for a while).
Nothing else in Dropbox is read or touched. Not connected yet (no rclone config) is not an error.
"""
from __future__ import annotations

import collections
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import uuid
import zipfile

ROOT = pathlib.Path(os.environ.get("BRONZE", "/srv/personal-data/bronze"))
INBOX = ROOT / "inbox"
CONFIG = pathlib.Path(os.environ.get("DRIVE_RCLONE_CONFIG", "/var/lib/panopticon-drive/rclone.conf"))
REMOTE = "dropbox:"
PATTERNS = ("instagram-*.zip", "instagram-*/**")
EXPORT = re.compile(r"^((?:.*/)?instagram-[^/]+-\d{4}-\d{2}-\d{2}-[^/]+)/(.+)$")  # folder, file inside it
SETTLE = dt.timedelta(minutes=10)  # Meta may still be writing a younger file
# Meta stamps a folder's files with one time however late they arrive: watch the listing instead
UNCHANGED = dt.timedelta(hours=2)
SPARE = 5 << 30  # leave this much free on the data share
OWNER = re.compile(r"(?:^|/)instagram-(.+?)-\d{4}-\d{2}-\d{2}-[^/]*")  # export folder or zip name: the account


def allowed(path: str, accounts: str | None = None) -> bool:
    """Only the accounts listed in INSTAGRAM_ACCOUNTS (comma separated) are taken; empty means all.
    Another account's exports stay in Dropbox, untouched: their messages cannot be told apart later."""
    names = {a.strip().lower() for a in (os.environ.get("INSTAGRAM_ACCOUNTS", "") if accounts is None else accounts).split(",") if a.strip()}
    if not names:
        return True
    m = OWNER.search(path)
    return bool(m) and m.group(1).lower() in names


def doubled(listing: list[dict]) -> set:
    """Two files listed under one path (some drives allow it): the path does not say which."""
    return {p for p, n in collections.Counter(f["Path"] for f in listing).items() if n > 1}


def wanted(listing: list[dict], known: dict, now: dt.datetime) -> list[dict]:
    """Files not yet taken, or changed since. `known`: file id -> (size, modtime)."""
    twice = doubled(listing)
    out = []
    for f in listing:
        changed = dt.datetime.fromisoformat(f["ModTime"].replace("Z", "+00:00"))
        if f["Path"] in twice or f["Size"] <= 0 or now - changed < SETTLE:
            continue
        if known.get(f["ID"]) != (f["Size"], f["ModTime"]):
            out.append(f)
    return out


def folders(listing: list[dict]) -> dict:
    """export folder -> its files, each with its path inside the export as "Inner"."""
    out: dict = {}
    for f in listing:
        m = EXPORT.match(f["Path"])
        if m:
            out.setdefault(m.group(1), []).append({**f, "Inner": m.group(2)})
    return out


def signature(files: list[dict]) -> str:
    seen = sorted((f["Inner"], f["Size"]) for f in files)
    return hashlib.sha256(json.dumps(seen).encode()).hexdigest()


def fresh(files: list[dict], known: dict) -> list[dict]:
    """Files of an export folder not yet taken; the profile goes with every batch, since it says
    whose messages were sent."""
    new = [f for f in files if known.get(f["ID"]) != (f["Size"], f["ModTime"])]
    if new:
        new += [f for f in files if f["Inner"].endswith("personal_information/personal_information.json") and f not in new]
    return new


def removable(listing: list[dict], taken: list[tuple], imported: dict) -> list[dict]:
    """Dropbox files safe to remove: unchanged since they were copied, and that content imported.
    `taken`: (drive id, size, modtime, sha256) not yet removed. `imported`: sha256 -> True once
    the manifest has it as an imported Instagram export with the filed copy on disk."""
    twice = doubled(listing)
    here = {f["ID"]: f for f in listing if f["Path"] not in twice}
    out = []
    for drive_id, size, modtime, digest in taken:
        f = here.get(drive_id)
        if f and (f["Size"], f["ModTime"]) == (size, modtime) and imported.get(digest):
            out.append(f)
    return out


def rclone(*args: str) -> str:
    done = subprocess.run(["rclone", "--config", str(CONFIG), "--cache-dir", "/tmp/rclone", *args],
                          capture_output=True, text=True, timeout=6 * 3600)
    if done.returncode:
        raise RuntimeError(f"rclone {args[0]} failed ({done.returncode}): {done.stderr.strip()[-400:]}")
    return done.stdout


def listing() -> list[dict]:
    includes = [a for pattern in PATTERNS for a in ("--include", pattern)]
    return json.loads(rclone("lsjson", REMOTE, "--recursive", "--files-only", "--fast-list", "--ignore-case", *includes))


def room(needed: int) -> None:
    if shutil.disk_usage(INBOX / "incoming").free < needed + SPARE:
        raise RuntimeError(f"not enough free space for {needed:,} bytes")


def hand_over(conn, part: pathlib.Path, base: str, files: list[dict]) -> None:
    """Moves a finished archive into the inbox and remembers which Dropbox files are in it."""
    digest = hashlib.sha256()
    with part.open("rb") as fh:
        for block in iter(lambda: fh.read(8 << 20), b""):
            digest.update(block)
    os.chmod(part, 0o440)
    name = part.name.removesuffix(".part")
    (INBOX / "complete" / (name + ".upload.json")).write_text(json.dumps({"filename": base, "uploaded_by": "dropbox"}))
    part.rename(INBOX / "complete" / name)
    with conn.cursor() as cur:
        cur.executemany(
            "insert into drive_files (drive_id, path, size, modtime, sha256) values (%s,%s,%s,%s,%s) "
            "on conflict (drive_id) do update set path=excluded.path, size=excluded.size, modtime=excluded.modtime, "
            "sha256=excluded.sha256, taken_at=now(), removed_at=null",
            [(f["ID"], f["Path"], f["Size"], f["ModTime"], digest.hexdigest()) for f in files])


def take_folder(conn, folder: str, files: list[dict]) -> None:
    base = folder.rsplit("/", 1)[-1][:175] + ".zip"
    name = f"{uuid.uuid4().hex}__{base}"
    part = INBOX / "incoming" / (name + ".part")
    stage = INBOX / "incoming" / (name + ".dir")
    total = sum(f["Size"] for f in files)
    room(2 * total)  # the loose files and the archive
    try:
        stage.mkdir()
        wanted_list = stage.with_suffix(".list")
        wanted_list.write_text("".join(f["Inner"] + "\n" for f in files), encoding="utf-8")
        rclone("copy", REMOTE + folder, str(stage), "--files-from-raw", str(wanted_list))
        with zipfile.ZipFile(part, "w") as zf:
            for f in sorted(files, key=lambda f: f["Inner"]):
                local = stage / f["Inner"]
                if ".." in f["Inner"].split("/") or not local.is_file() or local.stat().st_size != f["Size"]:
                    raise RuntimeError("a copied file is missing or differs in size from Dropbox's")
                packed = zipfile.ZIP_DEFLATED if f["Inner"].endswith((".json", ".html")) else zipfile.ZIP_STORED
                zf.write(local, f["Inner"], compress_type=packed)
        hand_over(conn, part, base, files)
    finally:
        part.unlink(missing_ok=True)
        stage.with_suffix(".list").unlink(missing_ok=True)
        shutil.rmtree(stage, ignore_errors=True)


def take(conn, f: dict) -> None:
    base = f["Path"].rsplit("/", 1)[-1][:180]
    part = INBOX / "incoming" / f"{uuid.uuid4().hex}__{base}.part"
    room(f["Size"])
    try:
        rclone("copyto", REMOTE + f["Path"], str(part))  # rclone checks the checksum
        if part.stat().st_size != f["Size"]:
            raise RuntimeError("copied size differs from Dropbox's")
        hand_over(conn, part, base, [f])
    finally:
        part.unlink(missing_ok=True)


def remove(conn, files: list[dict]) -> None:
    """Deletes exactly these files, then any export folder that left empty."""
    names = pathlib.Path("/tmp/panopticon-remove.list")
    names.write_text("".join(f["Path"] + "\n" for f in files), encoding="utf-8")
    rclone("delete", REMOTE, "--files-from-raw", str(names))
    with conn.cursor() as cur:
        cur.executemany("update drive_files set removed_at=now() where drive_id=%s", [(f["ID"],) for f in files])
    emptied = {m.group(1) for f in files if (m := EXPORT.match(f["Path"]))}
    for folder in emptied:
        parent = folder.rsplit("/", 1)[0] if "/" in folder else ""
        top = parent if parent.rsplit("/", 1)[-1].startswith("meta-") else folder
        try:
            rclone("rmdirs", REMOTE + top)  # empty folders only
        except RuntimeError as exc:
            print(f"left a folder behind: {exc}", file=sys.stderr)


def main() -> int:
    if not CONFIG.exists() or "[dropbox]" not in CONFIG.read_text():
        print("Dropbox is not connected yet")
        return 0
    import psycopg

    found = [f for f in listing() if allowed(f["Path"])]
    errors = fetched = removed = 0
    with psycopg.connect(os.environ.get("PG_DSN", "dbname=panopticon"), autocommit=True) as conn:
        known = {i: (s, m) for i, s, m in conn.execute("select drive_id, size, modtime from drive_files")}
        now = dt.datetime.now(dt.timezone.utc)
        grouped = folders(found)
        waiting = 0
        for folder, files in grouped.items():
            new = fresh(files, known)
            if not new:
                continue
            since = conn.execute(
                "insert into drive_folders (folder, signature) values (%s,%s) on conflict (folder) do update set "
                "signature=excluded.signature, since=case when drive_folders.signature=excluded.signature "
                "then drive_folders.since else now() end returning since", (folder, signature(files))).fetchone()[0]
            if now - since < UNCHANGED:
                waiting += 1
                continue
            try:
                take_folder(conn, folder, new)
                fetched += 1
            except Exception as exc:  # the next run tries again
                errors += 1
                print(f"could not take an export: {exc}", file=sys.stderr)
        loose = [f for f in found if not EXPORT.match(f["Path"])]
        for f in wanted(loose, known, now):
            try:
                take(conn, f)
                fetched += 1
            except Exception as exc:  # the next run tries again
                errors += 1
                print(f"could not take an export: {exc}", file=sys.stderr)
        taken = conn.execute("select drive_id, size, modtime, sha256 from drive_files where removed_at is null").fetchall()
        imported = {}
        for digest, path, size in conn.execute(
                "select sha256, stored_path, size_bytes from manifest where kind='meta-instagram' and status='imported' "
                "and sha256 = any(%s)", ([t[3] for t in taken],)):
            filed = pathlib.Path(path or "/nonexistent")
            imported[digest] = filed.is_file() and filed.stat().st_size == size
        done = removable(found, taken, imported)
        if done:
            try:
                remove(conn, done)
                removed = len(done)
            except Exception as exc:
                errors += 1
                print(f"could not remove imported files: {exc}", file=sys.stderr)
    newest = max((f["ModTime"] for f in found), default="none")[:10]
    print(f"export files in Dropbox: {len(found)} in {len(grouped)} folders (newest {newest}), exports copied {fetched}, "
          f"folders still settling {waiting}, files deleted from Dropbox {removed}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
