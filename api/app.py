"""Panopticon portal API.

Runs as user `portal` on 127.0.0.1:8090 behind Caddy + tailscale serve.
Authentication (AUTH_MODE): "oidc" (OpenID Connect, authorization code + PKCE; Authentik is the tested provider),
"local" (login page, users in the local_users table) or "none" (no sign-in at all; only for a private network).
A signed session cookie carries the user. Every /api route except /api/auth/* requires a session
(default deny, see `require_session`).
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import os
import pathlib
import re
import secrets
import sys
import time
import urllib.parse
import uuid

import duckdb
import psycopg
from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool
from starlette.middleware.sessions import SessionMiddleware

import activitywatch
import ask
import docfields
import documents
import extras
import faces
import health
import insights
import localauth
import location
import money
import parsers
import mentions
import people
import phone
import sources
import stats
import tasks
import healthview
import uploads

AUTH_MODE = os.environ.get("AUTH_MODE", "oidc").strip().lower()
if AUTH_MODE not in ("oidc", "local", "none"):
    raise SystemExit("AUTH_MODE must be oidc, local or none")
# Plain-http use (a local test, or a LAN without TLS) needs COOKIE_SECURE=0; behind HTTPS leave it on.
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "1").strip().lower() not in ("0", "false", "no")
PUBLIC_URL = os.environ.get("PUBLIC_URL", "http://localhost:8081").rstrip("/")
ALLOWED_GROUPS = {g for g in os.environ.get("ALLOWED_GROUPS", "").split(",") if g}
SESSION_HOURS = int(os.environ.get("SESSION_HOURS", "12"))
GOLD_DB = os.environ.get("GOLD_DB", "/srv/local/gold/panopticon.duckdb")
INBOX = pathlib.Path(os.environ.get("INBOX", "/srv/personal-data/bronze/inbox"))
MAX_UPLOAD = int(os.environ.get("MAX_UPLOAD_BYTES") or 200 * 1024**3)  # blank means the default
LAST_RUN = pathlib.Path(os.environ.get("LAST_RUN_FILE", "/var/lib/panopticon/last-run.txt"))
TRIGGER = pathlib.Path(os.environ.get("ROUTER_TRIGGER", "/var/lib/panopticon/trigger/upload-done"))
PG_DSN = os.environ.get("PG_DSN", "dbname=panopticon")
TUS_HEADERS = {"Tus-Resumable": "1.0.0"}

app = FastAPI(title="Panopticon", docs_url=None, redoc_url=None, openapi_url=None)
oauth = OAuth()
if AUTH_MODE == "oidc":
    oauth.register(
        "oidc",
        server_metadata_url=os.environ["OIDC_ISSUER"].rstrip("/") + "/.well-known/openid-configuration",  # https://auth.example.com/application/o/panopticon/
        client_id=os.environ["OIDC_CLIENT_ID"],
        client_secret=os.environ["OIDC_CLIENT_SECRET"],
        client_kwargs={"scope": "openid email profile", "code_challenge_method": "S256"},
    )
elif AUTH_MODE == "none":
    print("panopticon: AUTH_MODE=none, anyone who can reach this server has full access", file=sys.stderr, flush=True)


# ---------- auth ----------
NO_LOGIN_USER = {"sub": "local", "username": "local", "name": "Local user", "email": None, "groups": [], "exp": 2 ** 62}


def current_user(request: Request) -> dict | None:
    if AUTH_MODE == "none":
        return NO_LOGIN_USER
    user = request.session.get("user")
    if not user or user.get("exp", 0) < time.time():
        return None
    return user


def _harden(response: Response) -> Response:
    """Defaults for every API answer, refusals included; a route that sets its own value (documents, thumbnails) keeps it."""
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    return response


@app.middleware("http")
async def require_session(request: Request, call_next):
    path = request.url.path
    # /api/ingest/* is for devices: it has no browser session and checks a device token itself
    if path.startswith("/api/") and not path.startswith(("/api/auth/", "/api/ingest/")):
        if current_user(request) is None:
            return _harden(JSONResponse({"error": "unauthenticated"}, status_code=401))
        # other *.ts.net hosts count as "same site", so SameSite=Lax alone is not enough
        origin = request.headers.get("Origin")
        if request.method not in ("GET", "HEAD", "OPTIONS") and origin and origin != PUBLIC_URL:
            return _harden(JSONResponse({"error": "cross-origin request refused"}, status_code=403))
    response = await call_next(request)
    if path.startswith("/api/"):
        _harden(response)
        # the sign-in itself has the user only after the callback has run
        user = current_user(request)
        if user:
            await run_in_threadpool(extras.record, PG_DSN, user.get("username") or "?", request.method, path,
                                    "" if path.startswith("/api/auth/") else request.url.query, response.status_code,
                                    localauth.client_address(request))
    return response


# Added last so it is the outermost middleware: the session must be loaded before
# require_session runs (Starlette runs the most recently added middleware first).
app.add_middleware(
    SessionMiddleware,
    secret_key=os.environ.get("SESSION_SECRET") or (secrets.token_urlsafe(48) if AUTH_MODE == "none" else os.environ["SESSION_SECRET"]),
    session_cookie="panopticon_session",
    max_age=SESSION_HOURS * 3600,
    same_site="lax",
    https_only=COOKIE_SECURE,
)


def safe_next(value: str | None) -> str:
    # only same-site relative paths: no scheme, no host, no "//host", no backslash, and no control characters
    # (browsers drop a tab or newline inside a URL, so "/<tab>/host" would otherwise become "//host")
    if (value and value.isprintable() and value.startswith("/") and not value.startswith("//") and "\\" not in value
            and not urllib.parse.urlsplit(value).netloc and not urllib.parse.urlsplit(value).scheme):
        return value
    return "/"


def login_form(request: Request, next_url: str, error: str = "", status: int = 200) -> Response:
    request.session["csrf"] = secrets.token_urlsafe(24)
    return Response(localauth.login_page(next_url, request.session["csrf"], error), status_code=status, media_type="text/html",
                    headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY",
                             "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'"})


@app.get("/api/auth/login")
async def login(request: Request, next: str | None = None):
    if AUTH_MODE == "none" or (AUTH_MODE == "local" and current_user(request)):
        target = safe_next(next)
        # the pattern code scanning recognises: a relative target has no host part
        if urllib.parse.urlparse(target).netloc == "" and urllib.parse.urlparse(target).scheme == "":
            return RedirectResponse(target, status_code=302)
        return RedirectResponse("/", status_code=302)
    if AUTH_MODE == "local":
        return login_form(request, safe_next(next))
    request.session["next"] = safe_next(next)
    return await oauth.oidc.authorize_redirect(request, PUBLIC_URL + "/api/auth/callback")


@app.post("/api/auth/login")
async def login_submit(request: Request):
    if AUTH_MODE != "local":
        raise HTTPException(404, "not found")
    origin = request.headers.get("Origin")
    if origin and origin != PUBLIC_URL:
        raise HTTPException(403, "cross-origin request refused")
    if int(request.headers.get("Content-Length") or 0) > 4096:
        raise HTTPException(413, "too large")
    form = {k: v[0] for k, v in urllib.parse.parse_qs((await request.body()).decode("utf-8", "replace")).items()}
    next_url = safe_next(form.get("next"))
    if not secrets.compare_digest(form.get("csrf", "").encode(), str(request.session.get("csrf", "-")).encode()):
        return login_form(request, next_url, "The page expired. Try again.", 400)
    username = form.get("username", "").strip()[:100]
    address = localauth.client_address(request)
    ukey = username.lower()
    wait = max(localauth.by_user.wait(ukey), localauth.by_address.wait(address))
    if wait:
        return login_form(request, next_url, f"Too many attempts. Try again in {int(wait // 60) + 1} min.", 429)
    row = await run_in_threadpool(localauth.get_user, PG_DSN, username) if username else None
    good = await run_in_threadpool(localauth.verify_password, form.get("password", ""), row["hash"] if row else None)
    if not (good and row and not row["disabled"]):
        localauth.by_user.failed(ukey)
        localauth.by_address.failed(address)
        return login_form(request, next_url, "Wrong user name or password.", 401)
    localauth.by_user.ok(ukey)
    await run_in_threadpool(localauth.touch, PG_DSN, row["username"])
    request.session.clear()
    request.session["user"] = {"sub": row["username"], "username": row["username"], "name": row["username"], "email": None,
                               "groups": [], "exp": int(time.time()) + SESSION_HOURS * 3600}
    return RedirectResponse(next_url, status_code=303)


@app.get("/api/auth/callback")
async def callback(request: Request):
    if AUTH_MODE != "oidc":
        raise HTTPException(404, "not found")
    try:
        token = await oauth.oidc.authorize_access_token(request)
    except OAuthError as exc:
        raise HTTPException(401, f"sign-in failed: {exc.error}") from exc
    info = token.get("userinfo") or {}
    groups = list(info.get("groups") or [])
    if ALLOWED_GROUPS and not ALLOWED_GROUPS.intersection(groups):
        request.session.clear()
        raise HTTPException(403, "not allowed")
    request.session["user"] = {
        "sub": info.get("sub"),
        "username": info.get("preferred_username") or info.get("nickname"),
        "name": info.get("name"),
        "email": info.get("email"),
        "groups": groups,
        "exp": int(time.time()) + SESSION_HOURS * 3600,
    }
    request.session["id_token"] = token.get("id_token")
    return RedirectResponse(request.session.pop("next", "/"), status_code=302)


@app.post("/api/auth/logout")
async def logout(request: Request):
    """POST only: a link or image on another page must not be able to sign the person out. The web app calls this
    with fetch, which sends the real Origin (a plain form POST sends `Origin: null` under the no-referrer policy,
    and that is refused like any other foreign origin). Answers with where to go next, because the OIDC provider's
    sign-out page is on another origin and a fetch cannot follow a redirect there."""
    origin = request.headers.get("Origin")
    if origin and origin != PUBLIC_URL:
        raise HTTPException(403, "cross-origin request refused")
    id_token = request.session.get("id_token")
    request.session.clear()
    target = "/"
    if AUTH_MODE == "oidc":
        meta = await oauth.oidc.load_server_metadata()
        end = meta.get("end_session_endpoint")
        if end and id_token:
            target = f"{end}?id_token_hint={id_token}"
    return JSONResponse({"redirect": target}, headers={"Cache-Control": "no-store"})


@app.get("/api/auth/verify")
async def verify(request: Request):
    """Caddy forward_auth target for the static app and Paperless."""
    user = current_user(request)
    if user:
        # Caddy hands this to Paperless as the signed-in name; header values must be ASCII
        name = user.get("username") or ""
        return Response(status_code=204, headers={"X-Panopticon-User": name} if name.isascii() else {})
    if request.query_params.get("app") == "documents":
        # asked from another port: sign in on the portal, which then sends the browser back
        return RedirectResponse(f"{PUBLIC_URL}/api/auth/login?next=/documents", status_code=302)
    nxt = safe_next(request.headers.get("X-Forwarded-Uri"))
    return RedirectResponse(f"/api/auth/login?next={nxt}", status_code=302)


@app.get("/api/me")
async def me(request: Request):
    u = current_user(request)
    return {k: u[k] for k in ("username", "name", "email", "groups")}


def _version() -> str:
    """The release the host was deployed from (`panopticon-deploy` installs VERSION next to the code)."""
    for base in (pathlib.Path(__file__).resolve().parent.parent, pathlib.Path("/opt/panopticon")):
        try:
            return (base / "VERSION").read_text().strip()[:40] or "unknown"
        except OSError:
            continue
    return "unknown"


@app.get("/api/version")
async def version():
    """The code's version, and the release the last deploy recorded in the database (they differ only mid-upgrade)."""
    def recorded() -> str | None:
        try:
            with psycopg.connect(PG_DSN, connect_timeout=3) as conn:
                row = conn.execute("select value from panopticon_meta where key = 'release'").fetchone()
            return row[0] if row else None
        except psycopg.Error:
            return None
    return {"version": _version(), "deployed": await run_in_threadpool(recorded)}


# ---------- overview ----------
@app.get("/api/overview")
async def overview():
    try:
        con = duckdb.connect(GOLD_DB, read_only=True)
    except duckdb.Error:
        return JSONResponse({"error": "analytics database is being rebuilt, try again shortly"}, 503)
    try:
        rows = con.execute(
            "select table_name from information_schema.tables "
            "where table_schema not in ('information_schema','pg_catalog') order by 1"
        ).fetchall()
        tables = {}
        for (name,) in rows:
            try:
                tables[name] = con.execute(f'select count(*) from "{name}"').fetchone()[0]
            except duckdb.Error:
                tables[name] = None
    finally:
        con.close()
    return {"tables": tables, "pipeline": pipeline_status()}


def pipeline_status() -> dict:
    if not LAST_RUN.exists():
        return {"state": "unknown"}
    text = LAST_RUN.read_text()
    steps = dict(re.findall(r"^(\w+) exit=(\d+)$", text, re.M))
    finished = re.search(r"^finished (\S+)", text, re.M)
    failed = re.search(r"failed: (.*)$", text, re.M)
    return {
        "finished": finished.group(1) if finished else None,
        "steps": {k: int(v) for k, v in steps.items()},
        "failed": (failed.group(1).strip() if failed else None),
        "state": "ok" if failed and failed.group(1).strip() == "none" else "failed",
    }


# ---------- inbox ----------
@app.get("/api/inbox")
async def inbox(limit: int = 200):
    limit = max(1, min(limit, 1000))
    with psycopg.connect(PG_DSN) as conn:
        cur = conn.execute(
            "select id, received_at, original_name, size_bytes, kind, status, uploaded_by, detail, account "
            "from manifest order by received_at desc limit %s",
            (limit,),
        )
        cols = [c.name for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


@app.post("/api/inbox/{manifest_id}/account")
async def set_account(manifest_id: int, request: Request):
    """Answer for an archive that is waiting to be told which account it came from; the
    other waiting parts of the same export get the same answer."""
    account = parsers.normalise_account(str((await request.json()).get("account", "")))
    if not account:
        raise HTTPException(400, "account is required")
    with psycopg.connect(PG_DSN) as conn:
        row = conn.execute(
            "select original_name from manifest where id=%s and kind='google-takeout' and status='filed' "
            "and account is null", (manifest_id,)).fetchone()
        if not row:
            raise HTTPException(409, "that file is not waiting for an account")
        export = re.search(r"takeout-\d{8}T\d{6}Z", row[0])
        cur = conn.execute(
            "update manifest set account=%s, detail=null where kind='google-takeout' and status='filed' "
            "and account is null and (id=%s or strpos(original_name, %s) > 0)",
            (account, manifest_id, export.group(0) if export else "\x01"))
        updated = cur.rowcount
    poke_router()
    return {"updated": updated}


def poke_router() -> None:
    # inotify does not see changes through the NFS mount: poke a local file instead
    try:
        TRIGGER.touch()
    except OSError:
        pass  # the router's timer sweep picks it up


# ---------- uploads: minimal tus 1.0.0 (creation, termination) ----------
ID_RE = re.compile(r"[0-9a-f]{32}")  # used with fullmatch: "$" would also accept a trailing newline


def _inside(base: pathlib.Path, name: str) -> pathlib.Path:
    """`base/name`, refusing anything that resolves outside `base` (404, like an unknown upload)."""
    root = os.path.realpath(base)
    full = os.path.realpath(os.path.join(root, name))
    if not full.startswith(root + os.sep):
        raise HTTPException(404)
    return pathlib.Path(full)


def _paths(upload_id: str) -> tuple[pathlib.Path, pathlib.Path]:
    if not ID_RE.fullmatch(upload_id):
        raise HTTPException(404)
    base = INBOX / "incoming"
    return _inside(base, f"{upload_id}.part"), _inside(base, f"{upload_id}.json")


def _owned(info: pathlib.Path, request: Request) -> dict:
    """The upload's metadata, if it exists and was started by the signed-in user (404 either way)."""
    if not info.exists():
        raise HTTPException(404)
    meta = json.loads(info.read_text())
    if meta.get("uploaded_by") != current_user(request)["username"]:
        raise HTTPException(404)
    return meta


def _meta(header: str | None) -> dict:
    out = {}
    for item in (header or "").split(","):
        item = item.strip()
        if not item:
            continue
        key, _, val = item.partition(" ")
        try:
            out[key] = base64.b64decode(val).decode() if val else ""
        except Exception:
            out[key] = ""
    return out


def _safe_name(name: str) -> str:
    name = pathlib.PurePosixPath(name.replace("\\", "/")).name
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", name).strip(" .")
    return name[:180] or "upload"


@app.options("/api/uploads")
@app.options("/api/uploads/{upload_id}")
async def tus_options(upload_id: str | None = None):
    return Response(status_code=204, headers={**TUS_HEADERS, "Tus-Version": "1.0.0",
                    "Tus-Extension": "creation,termination", "Tus-Max-Size": str(MAX_UPLOAD)})


@app.post("/api/uploads")
async def tus_create(request: Request):
    try:
        length = int(request.headers["Upload-Length"])
    except (KeyError, ValueError):
        raise HTTPException(400, "Upload-Length required")
    if length <= 0 or length > MAX_UPLOAD:
        raise HTTPException(413, "too large")
    meta = _meta(request.headers.get("Upload-Metadata"))
    await run_in_threadpool(uploads.sweep, INBOX / "incoming")  # half-sent files of earlier days
    upload_id = uuid.uuid4().hex
    part, info = _paths(upload_id)
    part.touch(exist_ok=False)
    info.write_text(json.dumps({
        "id": upload_id, "length": length,
        "filename": _safe_name(meta.get("filename", "upload")),
        "uploaded_by": current_user(request)["username"],
        "account": parsers.normalise_account(meta.get("account")),
        "created": dt.datetime.now(dt.timezone.utc).isoformat(),
    }))
    return Response(status_code=201, headers={**TUS_HEADERS, "Location": f"/api/uploads/{upload_id}"})


@app.head("/api/uploads/{upload_id}")
async def tus_head(upload_id: str, request: Request):
    part, info = _paths(upload_id)
    length = _owned(info, request)["length"]
    try:
        have = uploads.offset(part, length)
    except uploads.Gone:
        info.unlink(missing_ok=True)  # the browser then starts this file again
        raise HTTPException(404)
    return Response(status_code=200, headers={**TUS_HEADERS, "Upload-Offset": str(have),
                    "Upload-Length": str(length), "Cache-Control": "no-store"})


@app.patch("/api/uploads/{upload_id}")
async def tus_patch(upload_id: str, request: Request):
    if request.headers.get("Content-Type") != "application/offset+octet-stream":
        raise HTTPException(415)
    part, info = _paths(upload_id)
    meta = _owned(info, request)
    try:
        new_offset, finished_elsewhere = await uploads.receive(
            part, meta["length"], int(request.headers.get("Upload-Offset", "-1")), request.stream())
    except uploads.Mismatch:
        raise HTTPException(409, "offset mismatch")
    except uploads.TooLong:
        raise HTTPException(413, "more data than Upload-Length")
    except uploads.Gone:
        info.unlink(missing_ok=True)
        raise HTTPException(404)
    if new_offset == meta["length"] and not finished_elsewhere:
        done = INBOX / "complete"
        try:
            # bronze is immutable: read-only for owner (portal) and group (collector) from here on;
            # the router only renames it, which needs directory rights, not file rights
            os.chmod(part, 0o440)
            # metadata first, so the router never sees a data file without it
            final = _inside(done, f"{upload_id}__{_safe_name(meta['filename'])}")
            info.rename(final.with_name(final.name + ".upload.json"))
            part.rename(final)
        except FileNotFoundError:
            pass  # another request for this upload finished it first
        poke_router()
    return Response(status_code=204, headers={**TUS_HEADERS, "Upload-Offset": str(new_offset)})


@app.delete("/api/uploads/{upload_id}")
async def tus_delete(upload_id: str, request: Request):
    part, info = _paths(upload_id)
    if info.exists():
        _owned(info, request)
    part.unlink(missing_ok=True)
    info.unlink(missing_ok=True)
    return Response(status_code=204, headers=TUS_HEADERS)


# ---------- Phase 1: devices, location ingest, timeline, map ----------
location.register(app, current_user, GOLD_DB, PG_DSN)
health.register(app, PG_DSN)
# ---------- Phase 2: face search ----------
faces.register(app)
# ---------- Phase 2: people profiles ----------
people.register(app, GOLD_DB)
mentions.register(app, GOLD_DB)
# ---------- Phase 3: documents (Paperless-ngx behind the portal) ----------
documents.register(app, current_user)
# ---------- Phase 4: insights and places ----------
insights.register(app, PG_DSN)
ask.register(app, current_user, PG_DSN, GOLD_DB)
# ---------- Phase 3: TickTick tasks ----------
tasks.register(app, PG_DSN)
# ---------- Health page ----------
healthview.register(app, PG_DSN)

stats.register(app, PG_DSN)
# ---------- access log, export tracker ----------
extras.register(app, PG_DSN)
money.register(app, PG_DSN, GOLD_DB)
docfields.register(app, PG_DSN)
activitywatch.register(app, PG_DSN)
phone.register(app, PG_DSN)
sources.register(app, PG_DSN, GOLD_DB)
