"""Face search: "who is this?" for an uploaded picture, without keeping it.

The picture goes from the request body (memory) to Immich's ML service, which returns an embedding
per face; those are compared with the embeddings of every face in the Immich library, read with the
read-only role, and of the faces found in social exports (importers/social_faces.py), in the portal's
own database. Nothing is written, nothing is added to Immich, and nothing about the search is logged.
"""
import datetime as dt
import io
import json
import os
import zipfile
import zoneinfo

ML_URL = os.environ.get("ML_URL", "http://127.0.0.1:3003").rstrip("/")
# must be the model the stored embeddings came from (tools/face-bench)
FACE_MODEL = os.environ.get("FACE_MODEL", "antelopev2")
IMMICH_DB_HOST = os.environ.get("IMMICH_DB_HOST", "127.0.0.1")
IMMICH_DB_USER = os.environ.get("IMMICH_DB_USER", "panopticon_ro")
PG_DSN = os.environ.get("PG_DSN", "dbname=panopticon")
DEFAULT_TZ = os.environ.get("DEFAULT_TZ", "UTC")
TILE = 192
MAX_IMAGE = 8 * 1024 * 1024
# HEIC originals, which browsers cannot read, are converted here first
MAX_ORIGINAL = 40 * 1024 * 1024
MAX_PIXELS = 110_000_000  # Pillow refuses above twice this, which lets a 200 MP phone picture through
LONG_EDGE = 1600
HEIF_BRANDS = (b"hei", b"hev", b"mif1", b"msf1")
MAX_FACES = 12
# cosine distances. Measured on the author's own faces: of unrelated pairs,
# about 1 in 10,000 fall under 0.637 and 1 in 1,000 under 0.717
STRONG, POSSIBLE, WEAK = 0.5, 0.637, 0.717
SIZES = {b"\xff\xd8\xff": "image/jpeg", b"\x89PNG": "image/png"}

# every distance is computed (no index): a few thousand faces, and no near misses
NEAREST = """
with scored as materialized (
  select f."assetId" as asset, f."personGroupId" as person, a."localDateTime"::date as day,
         f."imageWidth" as w, f."imageHeight" as h, f."boundingBoxX1" as x1, f."boundingBoxY1" as y1,
         f."boundingBoxX2" as x2, f."boundingBoxY2" as y2, s.embedding <=> %(probe)s::vector as distance
  from face_search s
  join asset_face f on f.id = s."faceId" and f."deletedAt" is null and f."isVisible"
  join asset a on a.id = f."assetId" and a."deletedAt" is null and a.visibility in ('timeline', 'archive')
)
select * from scored where distance <= %(limit)s order by distance limit 500
"""


def is_heif(data: bytes) -> bool:
    return data[4:8] == b"ftyp" and bytes(data[8:12]).startswith(HEIF_BRANDS)


def to_jpeg(data: bytes) -> bytes:
    """A HEIC picture as an upright, smaller JPEG without location or camera details. In memory only."""
    from PIL import Image
    from pillow_heif import register_heif_opener

    register_heif_opener()
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    with Image.open(io.BytesIO(data), formats=["HEIF"]) as picture:
        picture.thumbnail((LONG_EDGE, LONG_EDGE))  # the decoder has already turned it upright
        small = picture.convert("RGB")
    colours = small.info.get("icc_profile")
    small.info = {}  # nothing from the original may be written out, apart from its colour profile
    out = io.BytesIO()
    small.save(out, "JPEG", quality=92, icc_profile=colours)
    return out.getvalue()


SOCIAL = """
with scored as materialized (
  select f.id, f.manifest_id, f.member, p.kind, p.thread, p.sender, p.title, p.taken, m.kind as export,
         f.embedding <=> %(probe)s::vector as distance
  from faces f
  join face_pictures p on p.manifest_id = f.manifest_id and p.member = f.member and p.model = %(model)s
  join manifest m on m.id = f.manifest_id
)
select * from scored where distance <= %(limit)s order by distance limit 200
"""


def rank_social(rows: list[dict], zone: dt.tzinfo, pictures: int = 12) -> list[dict]:
    """The closest social-export faces (closest first), one per picture."""
    found: dict = {}
    for row in rows:
        key = (row["manifest_id"], row["member"])
        if key in found or len(found) >= pictures:
            continue
        taken = row["taken"]
        found[key] = {
            "id": row["id"], "distance": round(float(row["distance"]), 3), "strength": strength(row["distance"]),
            "source": row["export"].removeprefix("meta-"), "kind": row["kind"], "thread": row["thread"],
            "sender": row["sender"], "title": row["title"],
            "date": taken.astimezone(zone).date().isoformat() if taken else None}
    return list(found.values())


def square(box: list[float], width: int, height: int) -> tuple[int, int, int, int]:
    """A square around a face (box in fractions), half again as big, for a thumbnail."""
    x1, y1, x2, y2 = box[0] * width, box[1] * height, box[2] * width, box[3] * height
    half = max(x2 - x1, y2 - y1) * 0.75 or 1
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    return round(cx - half), round(cy - half), round(cx + half), round(cy + half)


def render(data: bytes, box: list[float] | None) -> bytes:
    """A picture from an export as a clean JPEG: cut to the face, or the whole of it made smaller."""
    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(data)) as opened:
        picture = ImageOps.exif_transpose(opened).convert("RGB")
    if box:
        picture = picture.crop(square(box, *picture.size)).resize((TILE, TILE))
    else:
        picture.thumbnail((LONG_EDGE, LONG_EDGE))
    picture.info = {}
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=88)
    return out.getvalue()


def strength(distance: float) -> str:
    return "strong" if distance <= STRONG else "possible" if distance <= POSSIBLE else "weak"


def rank(rows: list[dict], names: dict, people: int = 8, examples: int = 4) -> list[dict]:
    """Groups the nearest faces (closest first) by person. Faces in no group stay apart."""
    found: dict = {}
    for row in rows:
        person = row["person"]
        entry = found.get(person)
        if entry is None:
            entry = found[person] = {
                "person": str(person) if person else None, "name": names.get(person) or None,
                "distance": round(float(row["distance"]), 3), "strength": strength(row["distance"]),
                "matches": 0, "examples": []}
        if row["distance"] <= POSSIBLE:
            entry["matches"] += 1
        if len(entry["examples"]) < examples and all(e["asset"] != str(row["asset"]) for e in entry["examples"]):
            entry["examples"].append({
                "asset": str(row["asset"]), "date": row["day"].isoformat(),
                "distance": round(float(row["distance"]), 3),
                "box": [row["x1"], row["y1"], row["x2"], row["y2"]], "width": row["w"], "height": row["h"]})
    return sorted(found.values(), key=lambda e: e["distance"])[:people]


def register(app) -> None:
    import httpx
    import psycopg
    from fastapi import HTTPException, Request, Response
    from psycopg.rows import dict_row
    from starlette.concurrency import run_in_threadpool

    def lookup(faces: list[dict]) -> list[dict]:
        password = os.environ.get("IMMICH_DB_PASSWORD")
        if not password:
            raise HTTPException(503, "face search has no database password; restart panopticon-api")
        try:
            with psycopg.connect(host=IMMICH_DB_HOST, dbname="immich", user=IMMICH_DB_USER, password=password,
                                 connect_timeout=10, row_factory=dict_row) as conn:
                out = []
                for face in faces:
                    rows = conn.execute(NEAREST, {"probe": face["embedding"], "limit": WEAK}).fetchall()
                    ids = list({r["person"] for r in rows if r["person"]})
                    names = {r["person"]: r["name"] for r in conn.execute(
                        'select "personGroupId" as person, name from person '
                        'where "personGroupId" = any(%s) and name <> \'\'', (ids,)).fetchall()}
                    out.append({"box": face["box"], "score": face["score"], "people": rank(rows, names)})
        except psycopg.OperationalError:
            raise HTTPException(503, "the Immich database is unreachable")
        with psycopg.connect(PG_DSN, row_factory=dict_row) as conn:
            for face, result in zip(faces, out):
                rows = conn.execute(SOCIAL, {"probe": face["embedding"] if isinstance(face["embedding"], str)
                                             else json.dumps(face["embedding"]),
                                             "limit": WEAK, "model": FACE_MODEL}).fetchall()
                result["social"] = rank_social(rows, zoneinfo.ZoneInfo(DEFAULT_TZ))
        return out

    @app.get("/api/faces/social/{face_id}")
    def social_picture(face_id: int, size: str = "face"):
        if size not in ("face", "picture"):
            raise HTTPException(400, "size is face or picture")
        with psycopg.connect(PG_DSN, row_factory=dict_row) as conn:
            row = conn.execute("select f.box, f.member, m.stored_path from faces f join manifest m on m.id = f.manifest_id "
                               "where f.id = %s", (face_id,)).fetchone()
        if not row:
            raise HTTPException(404, "no such face")
        try:
            with zipfile.ZipFile(row["stored_path"]) as zf:
                data = zf.read(row["member"])
            jpeg = render(data, row["box"] if size == "face" else None)
        except (OSError, KeyError, zipfile.BadZipFile):
            raise HTTPException(404, "the picture is no longer readable in its export")
        return Response(jpeg, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})

    async def body(request: Request, limit: int) -> bytearray:
        data = bytearray()
        async for chunk in request.stream():
            data += chunk
            if len(data) > limit:
                raise HTTPException(413, "picture too large")
        return data

    @app.post("/api/faces/convert")
    async def convert(request: Request):
        original = await body(request, MAX_ORIGINAL)
        if not is_heif(original):
            raise HTTPException(415, "send a HEIC picture")
        try:
            jpeg = await run_in_threadpool(to_jpeg, bytes(original))
        except ImportError:
            raise HTTPException(503, "HEIC support is not installed")
        except Exception as e:  # the decoder raises many types; none of the content is logged
            if type(e).__name__ == "DecompressionBombError":
                raise HTTPException(413, "picture has too many pixels")
            raise HTTPException(415, "could not read that HEIC picture")
        return Response(jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.post("/api/faces/search")
    async def search(request: Request):
        image = await body(request, MAX_IMAGE)
        kind = next((v for k, v in SIZES.items() if image.startswith(k)), None)
        if kind is None:
            raise HTTPException(415, "send a JPEG or PNG picture")
        entries = {"facial-recognition": {
            "detection": {"modelName": FACE_MODEL, "options": {"minScore": 0.6}},
            "recognition": {"modelName": FACE_MODEL}}}
        try:
            async with httpx.AsyncClient(timeout=120) as client:
                r = await client.post(f"{ML_URL}/predict", data={"entries": json.dumps(entries)},
                                      files={"image": ("search", bytes(image), kind)})
            r.raise_for_status()
            answer = r.json()
        except (httpx.HTTPError, ValueError):
            raise HTTPException(503, "the face recognition service did not answer")
        width, height = answer["imageWidth"], answer["imageHeight"]
        faces = []
        for f in answer["facial-recognition"]:
            b = f["boundingBox"]
            faces.append({"embedding": f["embedding"], "score": round(float(f["score"]), 2),
                          "box": [b["x1"] / width, b["y1"] / height, b["x2"] / width, b["y2"] / height]})
        faces.sort(key=lambda f: -(f["box"][2] - f["box"][0]) * (f["box"][3] - f["box"][1]))
        results = await run_in_threadpool(lookup, faces[:MAX_FACES]) if faces else []
        return Response(json.dumps({"detected": len(faces), "faces": results}), media_type="application/json",
                        headers={"Cache-Control": "no-store"})
