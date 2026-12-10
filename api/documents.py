"""Documents: the portal's own view of Paperless-ngx, which runs beside it as the engine.

The portal calls Paperless on loopback as the signed-in user; the browser never talks to it
for these pages. Only the routes below exist: this is not an open proxy.
No postponed annotations here: FastAPI must see the real `Request` type."""
import datetime as dt
import os
import re
import urllib.parse

PAPERLESS = os.environ.get("PAPERLESS_URL", "http://127.0.0.1:8000").rstrip("/")
PUBLIC_URL = os.environ.get("PUBLIC_URL", "http://localhost:8081").rstrip("/")
ACCEPT = "application/json; version=10"
MAX_UPLOAD = 100 * 1024**2
MAX_TEXT = 200_000
PAGE = 40
ORDERS = {"newest": "-created", "oldest": "created", "added": "-added", "title": "title", "best": None}
KINDS = {"tags": "tags", "correspondents": "correspondents", "types": "document_types"}
# shown in the page; anything else (a web page or SVG kept as a document) is only downloaded,
# so that nothing a stranger wrote can run as part of the portal
INLINE = {"application/pdf", "image/png", "image/jpeg", "image/webp", "image/gif", "text/plain"}


# 20261114, 2026-11-14, 2026_11_14 or 2026.11.14, not inside a longer number
NAME_DATE = re.compile(r"(?<!\d)((?:19|20)\d\d)([-_.]?)(\d\d)\2(\d\d)(?!\d)")


def date_in_name(name: str | None, today: dt.date | None = None) -> str | None:
    """The date written in a file name or title (PayStub20261114), year first. With several, such
    as a period's start and end, the last one. None: no believable date."""
    today = today or dt.date.today()
    found = None
    for year, _, month, day in NAME_DATE.findall(name or ""):
        try:
            value = dt.date(int(year), int(month), int(day))
        except ValueError:
            continue
        if 1990 <= value.year and value <= today + dt.timedelta(days=366):
            found = value.isoformat()
    return found


def list_params(q: str = "", tag: int = 0, correspondent: int = 0, doctype: int = 0, start: str = "",
                end: str = "", order: str = "newest", page: int = 1) -> dict:
    """Paperless query for one page of the list. Raises ValueError on a bad value."""
    if order not in ORDERS:
        raise ValueError("unknown order")
    out: dict = {"page": max(1, page), "page_size": PAGE, "truncate_content": "true"}
    q = q.strip()[:500]
    if q:
        out["query"] = q
    ordering = ORDERS[order] or (None if q else "-created")  # "best" is the search's own ranking
    if ordering:
        out["ordering"] = ordering
    if tag:
        out["tags__id__all"] = tag
    if correspondent:
        out["correspondent__id"] = correspondent
    if doctype:
        out["document_type__id"] = doctype
    for key, value in (("created__date__gte", start), ("created__date__lte", end)):
        if value:
            out[key] = dt.date.fromisoformat(value).isoformat()
    return out


def snippet(hit: dict | None) -> str | None:
    """Paperless marks matches with HTML; the page gets plain text."""
    text = (hit or {}).get("highlights") or ""
    text = re.sub(r"<[^>]*>", "", text)
    for entity, char in (("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&#x27;", "'"), ("&#39;", "'"), ("&amp;", "&")):
        text = text.replace(entity, char)
    return " ".join(text.split())[:300] or None


def card(d: dict) -> dict:
    return {"id": d["id"], "title": d.get("title") or d.get("original_file_name"), "created": str(d.get("created") or "")[:10],
            "added": d.get("added"), "correspondent": d.get("correspondent"), "doctype": d.get("document_type"),
            "tags": d.get("tags") or [], "pages": d.get("page_count"), "mime": d.get("mime_type"),
            "file": d.get("original_file_name"), "archived": bool(d.get("archived_file_name")), "snippet": snippet(d.get("__search_hit__"))}


def changes(body: dict) -> dict:
    """The editable fields of a document, checked; anything else is refused."""
    out: dict = {}
    for key, value in body.items():
        if key == "title" and isinstance(value, str) and value.strip():
            out["title"] = value.strip()[:128]
        elif key == "created" and isinstance(value, str):
            out["created"] = dt.date.fromisoformat(value).isoformat()
        elif key in ("correspondent", "doctype") and (value is None or type(value) is int):
            out["document_type" if key == "doctype" else key] = value
        elif key == "tags" and isinstance(value, list) and all(type(v) is int for v in value):
            out["tags"] = value
        else:
            raise ValueError(f"cannot change {key!r} like that")
    return out


def safe_filename(name: str) -> str:
    name = "".join(c for c in name.replace("\\", "/").rsplit("/", 1)[-1] if c.isprintable() and c != '"')
    return name.lstrip(". ")[-150:] or "document"


def register(app, current_user) -> None:
    import httpx
    from fastapi import HTTPException, Request, Response

    host = urllib.parse.urlsplit(PUBLIC_URL).hostname

    async def call(request: Request, method: str, path: str, accept: str = ACCEPT, **kw):
        name = (current_user(request) or {}).get("username") or ""
        if not name or not name.isascii():
            raise HTTPException(403, "no usable account name")
        headers = {"Remote-User": name, "Host": host, "Accept": accept}
        try:
            async with httpx.AsyncClient(base_url=PAPERLESS + "/api/", timeout=120) as client:
                r = await client.request(method, path, headers=headers, **kw)
        except httpx.HTTPError:
            raise HTTPException(502, "the document service is not answering")
        if r.status_code == 404:
            raise HTTPException(404, "not found")
        if r.status_code >= 400:
            # Paperless explains refused input; never pass on anything longer than that
            raise HTTPException(400 if r.status_code < 500 else 502, f"refused by the document service: {r.text[:200]}")
        return r

    async def get(request: Request, path: str, **params):
        return (await call(request, "GET", path, params=params)).json()

    async def body_of(request: Request) -> dict:
        try:
            body = await request.json()
        except ValueError:
            raise HTTPException(400, "not JSON")
        if not isinstance(body, dict):
            raise HTTPException(400, "not an object")
        return body

    def checked(fn, *args, **kw):
        try:
            return fn(*args, **kw)
        except ValueError as exc:
            raise HTTPException(400, str(exc)[:200])

    @app.get("/api/documents")
    async def documents(request: Request, q: str = "", tag: int = 0, correspondent: int = 0, doctype: int = 0,
                        start: str = "", end: str = "", order: str = "newest", page: int = 1):
        params = checked(list_params, q, tag, correspondent, doctype, start, end, order, page)
        found = await get(request, "documents/", **params)
        return {"total": found["count"], "page": params["page"], "pages": max(1, -(-found["count"] // PAGE)),
                "documents": [card(d) for d in found["results"]]}

    @app.get("/api/documents/meta")
    async def meta(request: Request):
        out = {}
        for key, path in KINDS.items():
            rows = (await get(request, path + "/", page_size=100000))["results"]
            out[key] = [{"id": r["id"], "name": r["name"], "color": r.get("color"), "count": r.get("document_count")}
                        for r in sorted(rows, key=lambda r: r["name"].casefold())]
        return out

    @app.get("/api/documents/tasks")
    async def tasks(request: Request):
        found = await get(request, "tasks/", page_size=50, ordering="-date_created", task_type="consume_file")
        rows = found["results"] if isinstance(found, dict) else found
        return {"tasks": [{"id": t["task_id"], "status": str(t.get("status", "")).lower(),
                           "file": (t.get("input_data") or {}).get("filename"), "at": t.get("date_created"),
                           "error": str((t.get("result_data") or {}).get("error_message") or "")[:300] or None,
                           "acknowledged": t.get("acknowledged"), "number": t["id"]} for t in rows]}

    @app.post("/api/documents/tasks/{number}/dismiss")
    async def dismiss(request: Request, number: int):
        await call(request, "POST", "tasks/acknowledge/", json={"tasks": [number]})
        return {}

    @app.get("/api/documents/trash")
    async def trash(request: Request):
        found = await get(request, "trash/", page_size=200)
        return {"total": found["count"],
                "documents": [{**card(d), "deleted": d.get("deleted_at")} for d in found["results"]]}

    @app.post("/api/documents/upload")
    async def upload(request: Request, filename: str):
        data = bytearray()
        async for chunk in request.stream():
            data += chunk
            if len(data) > MAX_UPLOAD:
                raise HTTPException(413, "larger than 100 MB: add it in Paperless itself")
        if not data:
            raise HTTPException(400, "empty file")
        dated = date_in_name(filename)
        r = await call(request, "POST", "documents/post_document/",
                       files={"document": (safe_filename(filename), bytes(data))},
                       data={"created": dated} if dated else None)
        return {"task": r.json()}

    @app.post("/api/documents/meta/{kind}")
    async def create(request: Request, kind: str):
        if kind not in KINDS:
            raise HTTPException(404, "unknown list")
        name = str((await body_of(request)).get("name", "")).strip()[:128]
        if not name:
            raise HTTPException(400, "a name is needed")
        # no automatic matching: a new label goes only where it is put
        r = await call(request, "POST", KINDS[kind] + "/", json={"name": name, "matching_algorithm": 0})
        return {"id": r.json()["id"], "name": name}

    @app.get("/api/documents/{doc}")
    async def one(request: Request, doc: int):
        d = await get(request, f"documents/{doc}/")
        return {**card(d), "text": (d.get("content") or "")[:MAX_TEXT],
                "notes": [{"id": n["id"], "note": n["note"], "created": n["created"]} for n in d.get("notes") or []]}

    @app.post("/api/documents/{doc}")
    async def change(request: Request, doc: int):
        body = await body_of(request)
        await call(request, "PATCH", f"documents/{doc}/", json=checked(changes, body))
        return {}

    @app.delete("/api/documents/{doc}")
    async def remove(request: Request, doc: int):
        await call(request, "DELETE", f"documents/{doc}/")  # to the trash
        return {}

    @app.post("/api/documents/{doc}/restore")
    async def restore(request: Request, doc: int):
        await call(request, "POST", "trash/", json={"action": "restore", "documents": [doc]})
        return {}

    @app.post("/api/documents/{doc}/notes")
    async def add_note(request: Request, doc: int):
        note = str((await body_of(request)).get("note", "")).strip()[:10000]
        if not note:
            raise HTTPException(400, "the note is empty")
        await call(request, "POST", f"documents/{doc}/notes/", json={"note": note})
        return {}

    @app.delete("/api/documents/{doc}/notes/{note}")
    async def delete_note(request: Request, doc: int, note: int):
        await call(request, "DELETE", f"documents/{doc}/notes/", params={"id": note})
        return {}

    async def file_of(request: Request, doc: int, path: str, attach: bool):
        r = await call(request, "GET", f"documents/{doc}/{path}/", accept="*/*; version=10")
        kind = r.headers.get("content-type", "").split(";")[0].strip().lower()
        disposition = r.headers.get("content-disposition", "")
        inline = not attach and kind in INLINE
        disposition = ("inline" if inline else "attachment") + (disposition[disposition.index(";"):] if ";" in disposition else "")
        headers = {"Content-Disposition": disposition, "X-Content-Type-Options": "nosniff",
                   "X-Frame-Options": "SAMEORIGIN", "Cache-Control": "private, max-age=300"}
        if kind != "application/pdf":  # the browser's PDF viewer does not run inside a sandbox
            headers["Content-Security-Policy"] = "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src 'self'"
        media = r.headers.get("content-type") if inline or kind in INLINE else "application/octet-stream"
        return Response(r.content, media_type=media, headers=headers)

    @app.get("/api/documents/{doc}/thumb")
    async def thumb(request: Request, doc: int):
        return await file_of(request, doc, "thumb", False)

    @app.get("/api/documents/{doc}/preview")
    async def preview(request: Request, doc: int):
        return await file_of(request, doc, "preview", False)

    @app.get("/api/documents/{doc}/download")
    async def download(request: Request, doc: int):
        return await file_of(request, doc, "download", True)
