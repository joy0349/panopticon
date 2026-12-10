#!/usr/bin/env python3
"""Faces in the pictures of social exports, for face search.

Each picture of an Instagram or Facebook export is sent to Immich's ML service, the same model the
Immich library was embedded with, and the faces go into the portal database (`faces`), which is on
the encrypted dataset. The pictures stay in their archive; nothing is added to Immich. Pictures
already looked at are skipped, so a run can be stopped and repeated.
"""
from __future__ import annotations

import datetime as dt
import io
import json
import os
import sys
import zipfile

import meta
import takeout

KINDS = ("meta-instagram", "meta-facebook")
PICTURES = (".jpg", ".jpeg", ".png", ".webp")
ML_URL = os.environ.get("ML_URL", "http://127.0.0.1:3003").rstrip("/")
FACE_MODEL = os.environ.get("FACE_MODEL", "antelopev2")  # must match api/faces.py
MIN_SCORE = 0.7        # Immich's own default for keeping a face
MIN_SIDE = 36          # pixels; smaller faces mostly match by accident
MAX_PICTURE = 25 * 1024 * 1024
GIVE_UP_AFTER = 5      # failures in a row: the service is down or the GPU is full


def is_picture(name: str) -> bool:
    return name.lower().endswith(PICTURES) and "stickers_used/" not in name


def moment(seconds) -> dt.datetime | None:
    return meta.when(seconds) if isinstance(seconds, (int, float)) else None


def references(node, found: dict, inherited: dict) -> None:
    """Every {"uri": picture, ...} anywhere in a JSON file, with the nearest time and caption."""
    if isinstance(node, list):
        for item in node:
            references(item, found, inherited)
    elif isinstance(node, dict):
        here = dict(inherited)
        if moment(node.get("creation_timestamp")):
            here["taken"] = moment(node["creation_timestamp"])
        if isinstance(node.get("title"), str) and node["title"]:
            here["title"] = node["title"]
        uri = node.get("uri")
        if isinstance(uri, str) and is_picture(uri):
            found.setdefault(uri, here)
        for value in node.values():
            if isinstance(value, (dict, list)):
                references(value, found, here)


def context(zf: zipfile.ZipFile) -> dict[str, dict]:
    """picture member -> what the export says about it: kind, thread, sender, time, caption."""
    out: dict[str, dict] = {}
    for name in zf.namelist():
        if not name.endswith(".json"):
            continue
        thread = meta.THREAD_RE.search(name)
        if not thread and "media/" not in name:
            continue
        try:
            doc = meta.fix(json.loads(zf.read(name)))
        except ValueError:
            continue
        if thread and isinstance(doc, dict):
            title = doc.get("title") or ", ".join(p.get("name") or "" for p in doc.get("participants", []))
            for message in doc.get("messages", []):
                ms = message.get("timestamp_ms")
                for photo in message.get("photos") or []:
                    uri = photo.get("uri")
                    if uri:
                        out[uri] = {"kind": "message", "thread": title or thread.group(1),
                                    "sender": message.get("sender_name"),
                                    "taken": moment(ms / 1000) if ms else moment(photo.get("creation_timestamp"))}
        else:
            found: dict = {}
            references(doc, found, {})
            kind = name.rsplit("/", 1)[-1].removesuffix(".json").rstrip("0123456789_").replace("_", " ")
            for uri, info in found.items():
                out.setdefault(uri, {"kind": kind, **info})
    return out


def describe(member: str, known: dict) -> dict:
    info = known.get(member)
    if info is None:  # not mentioned anywhere: say what the folder says
        parts = member.split("/")
        info = {"kind": "message", "thread": parts[parts.index("messages") + 2].rsplit("_", 1)[0]} \
            if "messages" in parts[:-3] else {"kind": parts[-3] if len(parts) > 2 else "picture"}
    return {"kind": takeout.clean(info.get("kind"), 60) or "picture", "thread": takeout.clean(info.get("thread"), 300),
            "sender": takeout.clean(info.get("sender"), 300), "title": takeout.clean(info.get("title"), 500),
            "taken": info.get("taken")}


def faces_in(answer: dict) -> list[dict]:
    """The faces worth keeping from one ML answer, boxes as fractions of the picture."""
    width, height = answer["imageWidth"], answer["imageHeight"]
    out = []
    for face in answer["facial-recognition"]:
        b = face["boundingBox"]
        if min(b["x2"] - b["x1"], b["y2"] - b["y1"]) < MIN_SIDE:
            continue
        vector = face["embedding"]
        out.append({"box": [b["x1"] / width, b["y1"] / height, b["x2"] / width, b["y2"] / height],
                    "score": float(face["score"]),
                    "embedding": vector if isinstance(vector, str) else json.dumps(vector)})
    return out


def readable(data: bytes) -> bool:
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as picture:
            picture.verify()
        return True
    except Exception:  # the decoder raises many types
        return False


def predict(client, data: bytes) -> dict:
    entries = {"facial-recognition": {
        "detection": {"modelName": FACE_MODEL, "options": {"minScore": MIN_SCORE}},
        "recognition": {"modelName": FACE_MODEL}}}
    r = client.post(f"{ML_URL}/predict", data={"entries": json.dumps(entries)},
                    files={"image": ("picture", data)})
    r.raise_for_status()
    return r.json()


def store(conn, manifest_id: int, member: str, info: dict, found: list[dict], readable_: bool) -> None:
    with conn.transaction():
        conn.execute(
            "insert into face_pictures (manifest_id, member, model, kind, thread, sender, title, taken, faces) "
            "values (%(manifest_id)s, %(member)s, %(model)s, %(kind)s, %(thread)s, %(sender)s, %(title)s, "
            "%(taken)s, %(faces)s) on conflict do nothing",
            {**info, "manifest_id": manifest_id, "member": member, "model": FACE_MODEL,
             "faces": len(found) if readable_ else -1})
        for face in found:
            conn.execute(
                "insert into faces (manifest_id, member, box, score, embedding) values (%s, %s, %s, %s, %s::vector)",
                (manifest_id, member, face["box"], face["score"], face["embedding"]))


def scan(conn, client, manifest_id: int, path: str, limit: int | None = None) -> tuple[int, int, int]:
    """(pictures looked at, faces kept, failures)."""
    done = {r[0] for r in conn.execute("select member from face_pictures where manifest_id=%s", (manifest_id,))}
    looked = kept = failed = row = 0
    with zipfile.ZipFile(path) as zf:
        todo = [i for i in zf.infolist() if is_picture(i.filename) and i.filename not in done]
        if not todo:
            return 0, 0, 0
        known = context(zf)
        print(f"export {manifest_id}: {len(todo)} pictures to look at", flush=True)
        for item in todo[:limit]:
            data = zf.read(item) if item.file_size <= MAX_PICTURE else b""
            ok = bool(data) and readable(data)
            try:
                found = faces_in(predict(client, data)) if ok else []
            except Exception as exc:  # left unrecorded, so the next run tries again
                failed += 1
                row += 1
                print(f"export {manifest_id}: face service failed on a picture: {type(exc).__name__}", file=sys.stderr)
                if row >= GIVE_UP_AFTER:
                    raise RuntimeError("face service keeps failing; stopping until the next run")
                continue
            row = 0
            store(conn, manifest_id, item.filename, describe(item.filename, known), found, ok)
            looked += 1
            kept += len(found)
            if looked % 500 == 0:
                print(f"export {manifest_id}: {looked} pictures, {kept} faces", flush=True)
    return looked, kept, failed


def main() -> int:
    import httpx
    import psycopg

    limit = int(sys.argv[1]) if len(sys.argv) > 1 else None
    failures = 0
    with psycopg.connect(os.environ.get("PG_DSN", "dbname=panopticon"), autocommit=True) as conn, \
            httpx.Client(timeout=120) as client:
        exports = conn.execute(
            "select id, stored_path from manifest where kind = any(%s) and status in ('filed', 'imported', 'error') "
            "order by id", (list(KINDS),)).fetchall()
        for manifest_id, path in exports:
            try:
                looked, kept, failed = scan(conn, client, manifest_id, path, limit)
            except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
                print(f"export {manifest_id}: {exc}", file=sys.stderr)
                failures += 1
                continue
            failures += failed
            if looked:
                print(f"export {manifest_id}: done, {looked} pictures, {kept} faces, {failed} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
