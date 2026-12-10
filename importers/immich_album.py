#!/usr/bin/env python3
"""Copies the pictures of a social export into an Immich album, archived so they stay out of the
Photos view.

    IMMICH_KEY_FILE=... immich_album.py MANIFEST_ID "Album name" [LIMIT | describe]

`describe`, once Immich has finished processing, rewrites any description its metadata reading
overwrote (it can run after the description was set).

The key needs asset.upload, asset.read, asset.update, album.create, album.read and
albumAsset.create. What was uploaded is recorded in `immich_imports`, so a run can be repeated and
the uploads can be found again. A picture Immich already had is only added to the album: its
visibility, date and description are left alone.
"""
from __future__ import annotations

import datetime as dt
import mimetypes
import os
import sys
import zipfile

import social_faces

IMMICH_URL = os.environ.get("IMMICH_URL", "http://127.0.0.1:2283").rstrip("/")
BATCH = 100
GIVE_UP_AFTER = 5


def description(info: dict, source: str) -> str:
    """What the export says about a picture, for Immich's description field."""
    if info["kind"] == "message":
        text = f'{source} message in "{info["thread"] or "unknown conversation"}"'
        if info["sender"]:
            text += f", sent by {info['sender']}"
    else:
        text = f"{source} {info['kind']}"
        if info["title"]:
            text += f": {info['title']}"
    return text


def taken(info: dict, item: zipfile.ZipInfo) -> str:
    when = info["taken"] or dt.datetime(*item.date_time, tzinfo=dt.timezone.utc)
    return when.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def album_id(client, name: str, source: str) -> str:
    r = client.get("/api/albums")
    r.raise_for_status()
    same = [a["id"] for a in r.json() if a["albumName"] == name]
    if len(same) > 1:
        raise RuntimeError(f"more than one album is called {name!r}")
    if same:
        return same[0]
    r = client.post("/api/albums", json={"albumName": name,
                                         "description": f"Pictures from the {source} data export (archived)."})
    r.raise_for_status()
    return r.json()["id"]


def upload(client, data: bytes, filename: str, when: str) -> tuple[str, bool]:
    """(asset id, whether it is new)."""
    r = client.post("/api/assets",
                    data={"fileCreatedAt": when, "fileModifiedAt": when, "filename": filename, "visibility": "archive"},
                    files={"assetData": (filename, data, mimetypes.guess_type(filename)[0] or "application/octet-stream")})
    r.raise_for_status()
    body = r.json()
    return body["id"], body["status"] == "created"


def fill_album(conn, client, album: str, manifest_id: int) -> int:
    pending = [str(r[0]) for r in conn.execute(
        "select distinct asset_id from immich_imports where manifest_id=%s and not in_album", (manifest_id,))]
    for start in range(0, len(pending), BATCH):
        ids = pending[start:start + BATCH]
        r = client.put(f"/api/albums/{album}/assets", json={"ids": ids})
        r.raise_for_status()
        done = [x["id"] for x in r.json() if x.get("success") or x.get("error") == "duplicate"]
        conn.execute("update immich_imports set in_album=true where manifest_id=%s and asset_id = any(%s::uuid[])",
                     (manifest_id, done))
        if len(done) != len(ids):
            raise RuntimeError(f"Immich refused {len(ids) - len(done)} pictures for the album")
    return len(pending)


def redescribe(conn, client, manifest_id: int) -> int:
    source, path = conn.execute("select kind, stored_path from manifest where id=%s", (manifest_id,)).fetchone()
    source = source.removeprefix("meta-").capitalize()
    rows = conn.execute("select member, asset_id from immich_imports where manifest_id=%s and created", (manifest_id,)).fetchall()
    fixed = 0
    with zipfile.ZipFile(path) as zf:
        known = social_faces.context(zf)
        for member, asset in rows:
            r = client.get(f"/api/assets/{asset}")
            r.raise_for_status()
            if not (r.json().get("exifInfo") or {}).get("description"):
                text = description(social_faces.describe(member, known), source)
                client.put(f"/api/assets/{asset}", json={"description": text}).raise_for_status()
                fixed += 1
    print(f"checked {len(rows)} uploads, rewrote {fixed} descriptions")
    return 0


def run(conn, client, manifest_id: int, album_name: str, limit: int | None = None) -> int:
    row = conn.execute("select kind, stored_path from manifest where id=%s", (manifest_id,)).fetchone()
    if not row or row[0] not in social_faces.KINDS:
        raise RuntimeError(f"manifest {manifest_id} is not a social export")
    source = row[0].removeprefix("meta-").capitalize()
    done = {r[0] for r in conn.execute("select member from immich_imports where manifest_id=%s", (manifest_id,))}
    counts = {"new": 0, "already there": 0, "failed": 0}
    streak = 0
    with zipfile.ZipFile(row[1]) as zf:
        todo = [i for i in zf.infolist() if social_faces.is_picture(i.filename) and i.filename not in done]
        known = social_faces.context(zf)
        album = album_id(client, album_name, source)
        print(f"{len(todo)} pictures to import, {len(done)} done before", flush=True)
        for n, item in enumerate(todo[:limit], 1):
            info = social_faces.describe(item.filename, known)
            try:
                asset, new = upload(client, zf.read(item), item.filename.rsplit("/", 1)[-1], taken(info, item))
                if new:
                    client.put(f"/api/assets/{asset}", json={"description": description(info, source)}).raise_for_status()
            except Exception as exc:  # left unrecorded, so a repeat run tries again
                counts["failed"] += 1
                streak += 1
                status = getattr(getattr(exc, "response", None), "status_code", "")
                print(f"picture {n} failed: {type(exc).__name__} {status}", file=sys.stderr, flush=True)
                if streak >= GIVE_UP_AFTER:
                    raise RuntimeError("Immich keeps refusing; stopping")
                continue
            streak = 0
            counts["new" if new else "already there"] += 1
            conn.execute("insert into immich_imports (manifest_id, member, asset_id, created) values (%s,%s,%s,%s)",
                         (manifest_id, item.filename, asset, new))
            if n % BATCH == 0:
                fill_album(conn, client, album, manifest_id)
                print(f"{n} done: {counts}", flush=True)
        fill_album(conn, client, album, manifest_id)
    print(f"finished: {counts}")
    return 1 if counts["failed"] else 0


def main() -> int:
    import httpx
    import psycopg

    if len(sys.argv) not in (3, 4):
        print(__doc__, file=sys.stderr)
        return 2
    with open(os.environ["IMMICH_KEY_FILE"]) as fh:
        key = fh.read().strip()
    with psycopg.connect(os.environ.get("PG_DSN", "dbname=panopticon"), autocommit=True) as conn, \
            httpx.Client(base_url=IMMICH_URL, headers={"x-api-key": key}, timeout=300) as client:
        if sys.argv[3:] == ["describe"]:
            return redescribe(conn, client, int(sys.argv[1]))
        return run(conn, client, int(sys.argv[1]), sys.argv[2], int(sys.argv[3]) if len(sys.argv) == 4 else None)


if __name__ == "__main__":
    sys.exit(main())
