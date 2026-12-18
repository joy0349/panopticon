#!/usr/bin/env python3
"""The registry of every setting Panopticon reads: one table, three uses.

  settings.py example            print .env.example (generated from this table; do not edit that file by hand)
  settings.py check [DIR]        validate the env files under DIR (default /etc/panopticon); exit 1 on errors
  settings.py names              print the setting names, one per line

tests/test_settings_registry.py scans the code for environment reads and fails when a name is used but is not
listed here, or listed but used nowhere. That keeps the public configuration surface frozen on purpose: adding a
setting means adding it here, with a default and a description.

Files (relative to /etc/panopticon unless noted):
  site.env        non-secret site settings, read by every panopticon-* unit and by Caddy
  panopticon.env  secrets of the API (sign-in, session key, database)
  llm.env         the model server key
  build.env       read by panopticon-deploy when it builds the web app
  identity.env    Infisical login (only with SECRETS_BACKEND=infisical)
  secrets.d/<source>.env   per-source secrets (SECRETS_BACKEND=env)
  paperless       read by the Paperless compose project, not by Panopticon itself
"""
from __future__ import annotations

import pathlib
import re
import sys
from typing import NamedTuple


class S(NamedTuple):
    name: str
    file: str            # which env file it belongs in
    default: str = ""    # shown in .env.example; "" means no default
    required: str = ""   # "" optional, "always", or a condition in words ("AUTH_MODE=oidc")
    secret: bool = False
    desc: str = ""
    numeric: bool = False


SITE, PORTAL, LLM, BUILD, IDENT = "site.env", "panopticon.env", "llm.env", "build.env", "identity.env"

REGISTRY: list[S] = [
    # --- sign-in and site ---
    S("PUBLIC_URL", SITE, "http://localhost:8081", desc="the address people use in the browser; also checked against the Origin header"),
    S("AUTH_MODE", SITE, "oidc", desc="oidc | local | none. none means anyone who can reach the site has full access"),
    S("COOKIE_SECURE", SITE, "1", desc="set 0 only when serving plain http (a local test)", numeric=True),
    S("SESSION_HOURS", SITE, "12", desc="how long a sign-in lasts", numeric=True),
    S("SESSION_SECRET", PORTAL, required="AUTH_MODE=oidc or local", secret=True, desc="long random string that signs the session cookie"),
    S("OIDC_ISSUER", PORTAL, required="AUTH_MODE=oidc", desc="OpenID Connect issuer URL"),
    S("OIDC_CLIENT_ID", PORTAL, required="AUTH_MODE=oidc", desc="client id"),
    S("OIDC_CLIENT_SECRET", PORTAL, required="AUTH_MODE=oidc", secret=True, desc="client secret"),
    S("ALLOWED_GROUPS", PORTAL, desc="groups allowed to sign in (needs a `groups` claim). EMPTY MEANS ANY USER THE PROVIDER AUTHENTICATES"),
    S("DEFAULT_TZ", SITE, "UTC", desc="time zone for 'local day' everywhere (interface, analysis, dbt, Paperless). deploy also sets the database setting panopticon.tz from it"),
    S("SECRETS_BACKEND", SITE, "env", desc="env | infisical: where per-source secrets are read from"),
    # --- database ---
    S("PG_DSN", PORTAL, "dbname=panopticon", desc="connection string of the main database"),
    S("ASK_PG_DSN", PORTAL, required="always", secret=True, desc="connection string of the read-only role panopticon_ask, e.g. host=127.0.0.1 dbname=panopticon user=panopticon_ask password=..."),
    # --- model server ---
    S("LLM_URL", SITE, "http://127.0.0.1:8000/v1", desc="OpenAI-compatible model server you run yourself"),
    S("LLM_ALLOWED_HOSTS", SITE, required="always", desc="comma-separated host names model calls may go to. Required; unset means every model call is refused"),
    S("LLM_MODEL", SITE, desc="model for digests, receipts, document reading"),
    S("LLM_ASK_MODEL", SITE, desc="model for the Ask page (needs tool calling)"),
    S("LLM_EMBED_MODEL", SITE, desc="embedding model (1024 dimensions)"),
    S("LLM_ASK_FAST_MODEL", SITE, desc="optional second Ask model"),
    S("LLM_ASK_CONTEXT", SITE, "40000", desc="context size of the Ask model", numeric=True),
    S("LLM_ASK_FAST_CONTEXT", SITE, "6000", desc="context size of the fast Ask model", numeric=True),
    S("LLM_ASK_MODEL_NOTES", SITE, desc='JSON shown beside a model in Ask, e.g. {"model-name":"fast, weaker"}'),
    S("LLM_API_KEY", LLM, secret=True, desc="limit this key to the models above; a key that sees other models is refused"),
    # --- other services ---
    S("IMMICH_URL", SITE, desc="Immich address as the server reaches it"),
    S("IMMICH_DB_HOST", SITE, "127.0.0.1", desc="host of the Immich database (read-only role)"),
    S("IMMICH_DB_USER", SITE, "panopticon_ro", desc="the read-only role on the Immich database (create it with pipeline/scripts/immich-panopticon-ro.sql)"),
    S("ML_URL", SITE, "http://127.0.0.1:3003", desc="Immich machine-learning service (face search)"),
    S("FACE_MODEL", SITE, "antelopev2", desc="the Immich recogniser model name the stored embeddings came from"),
    S("JELLYFIN_URL", SITE, desc="Jellyfin address"),
    S("OPENWEBUI_URL", SITE, desc="Open WebUI address"),
    S("AUTHENTIK_URL", SITE, desc="Authentik address (presence importer)"),
    S("GATEWAY_HOST", SITE, desc="router/gateway address (presence importer)"),
    S("INSTAGRAM_ACCOUNTS", SITE, desc="Instagram accounts the Dropbox pickup takes, comma separated (empty = all)"),
    S("PAPERLESS_URL", SITE, "http://127.0.0.1:8000", desc="Paperless-ngx as the server reaches it"),
    S("PAPERLESS_USER", SITE, "admin", desc="Paperless user the importers act as"),
    S("MAIL_RELAY_HOST", SITE, desc="IMAP relay in front of Proton Bridge (pipeline mail collector)"),
    # --- Caddy ---
    S("PANOPTICON_HOST", SITE, "localhost", desc="site address Caddy serves (read by the caddy unit through a drop-in)"),
    S("PAPERLESS_ORIGIN", SITE, "http://localhost:8444", desc="public origin of the Paperless port (Caddy and the Paperless compose project)"),
    S("PANOPTICON_ORIGIN", "paperless", desc="Paperless compose only: the portal origin allowed to embed it"),
    S("AUTHENTIK_UPSTREAM", SITE, "127.0.0.1:9000", desc="only the optional Timelinize gate uses this"),
    # --- paths (units pin them with ReadWritePaths; change them only together with the units) ---
    S("BRONZE", SITE, "/srv/personal-data/bronze", desc="raw data root"),
    S("INBOX", SITE, "/srv/personal-data/bronze/inbox", desc="upload inbox (must be BRONZE/inbox)"),
    S("GOLD_DB", SITE, "/srv/local/gold/panopticon.duckdb", desc="DuckDB marts the portal reads"),
    S("MAIL_PARTS", SITE, "/srv/personal-data/bronze/proton-mail/parsed/part-*.parquet", desc="parsed mail files"),
    S("MAILDIR_ROOT", SITE, "/srv/personal-data/bronze/proton-mail/maildir", desc="synced mail"),
    S("MAILDOCS_OUTBOX", SITE, "/srv/local/maildocs", desc="mail attachments waiting for Paperless"),
    S("PAPERLESS_DIR", SITE, "/srv/local/paperless", desc="Paperless consume/media root"),
    S("PST_SCRATCH", SITE, "/srv/local/scratch", desc="scratch space for PST conversion"),
    S("LAST_RUN_FILE", SITE, "/var/lib/panopticon/last-run.txt", desc="file the nightly job writes its status to"),
    S("DRIVE_RCLONE_CONFIG", SITE, "/var/lib/panopticon-drive/rclone.conf", desc="rclone config for the Dropbox puller"),
    S("SPOTIFY_AUTH_FILE", SITE, "/var/lib/panopticon-spotify/auth.json", desc="Spotify tokens file"),
    S("ASK_DUCK_DIRS", SITE, "/srv/local/silver/,/srv/local/gold/", desc="directories DuckDB may read for Ask"),
    S("ROUTER_TRIGGER", SITE, "/var/lib/panopticon/trigger/upload-done", desc="file touched when an upload completes"),
    S("MAX_UPLOAD_BYTES", SITE, "", desc="largest single upload; blank means 200 GiB", numeric=True),
    # --- job budgets ---
    S("DOCREAD_BUDGET_S", SITE, desc="seconds of model time one document-reading run may use", numeric=True),
    S("MEANING_BUDGET_S", SITE, desc="seconds of embedding time one run may use", numeric=True),
    S("RECEIPT_BUDGET_S", SITE, desc="seconds of model time one receipt run may use", numeric=True),
    S("MAILDOCS_AT_ONCE", SITE, desc="mail attachments sent to Paperless per run", numeric=True),
    # --- secrets read by importers (portal secrets, in the secrets folder or secrets.d/<source>.env) ---
    S("IMMICH_DB_PASSWORD", "secrets.d/immich.env", required="always", secret=True, desc="password of the read-only Immich database role"),
    S("IMMICH_API_KEY", "secrets.d/immich.env", secret=True, desc="Immich API key with asset.read and asset.view (photo thumbnails)"),
    S("IMMICH_KEY_FILE", "tool", desc="immich_album.py only: file holding the API key"),
    S("JELLYFIN_API_KEY", "secrets.d/jellyfin.env", secret=True, desc="Jellyfin API key"),
    S("JELLYFIN_USER_ID", "secrets.d/jellyfin.env", desc="Jellyfin user whose watching is read"),
    S("OPENWEBUI_API_KEY", "secrets.d/openwebui.env", secret=True, desc="Open WebUI API key"),
    S("GITHUB_TOKEN", "secrets.d/github.env", secret=True, desc="GitHub token that can read your own activity (classic: read:user and repo; or fine-grained, read-only)"),
    S("GITHUB_API_URL", SITE, desc="GitHub GraphQL endpoint (default https://api.github.com/graphql; a GitHub Enterprise server has its own)"),
    S("TICKTICK_API_TOKEN", "secrets.d/ticktick.env", secret=True, desc="TickTick Open API token"),
    S("TAILSCALE_API_KEY", "secrets.d/tailscale.env", secret=True, desc="Tailscale API key (presence)"),
    S("AUTHENTIK_EVENTS_TOKEN", "secrets.d/authentik.env", secret=True, desc="Authentik API token (sign-in events)"),
    S("GATEWAY_SSH_KEY", "secrets.d/gateway.env", secret=True, desc="private key the gateway importer signs in with"),
    S("SIMPLEFIN_ACCESS_URL", "secrets.d/simplefin.env", secret=True, desc="SimpleFIN access URL (bank transactions)"),
    S("MAIL_BRIDGE_USER", "secrets.d/protonmail.env", desc="Proton Bridge user"),
    S("MAIL_BRIDGE_PASSWORD", "secrets.d/protonmail.env", secret=True, desc="Proton Bridge password"),
    # --- Infisical (only with SECRETS_BACKEND=infisical) ---
    S("INFISICAL_UNIVERSAL_AUTH_CLIENT_ID", IDENT, secret=True, desc="machine identity client id"),
    S("INFISICAL_UNIVERSAL_AUTH_CLIENT_SECRET", IDENT, secret=True, desc="machine identity client secret"),
    S("INFISICAL_PROJECT_ID", IDENT, desc="project id"),
    S("INFISICAL_DOMAIN", IDENT, desc="API address, e.g. https://secrets.example.com/api"),
    # --- build and development ---
    S("VITE_IMMICH_URL", BUILD, desc="where the browser reaches Immich, baked into the web build"),
    S("PANOPTICON_URL", "dev", desc="web/.env.local: live API the dev server proxies to"),
    S("PANOPTICON_COOKIE", "dev", secret=True, desc="web/.env.local: value of the panopticon_session cookie"),
]

BY_NAME = {s.name: s for s in REGISTRY}
FILE_TITLES = [
    (SITE, "site.env (not secret): read by every panopticon-* unit and by Caddy"),
    (PORTAL, "panopticon.env (secrets of the API)"),
    (LLM, "llm.env (the model server key)"),
    (IDENT, "identity.env (Infisical login; only with SECRETS_BACKEND=infisical)"),
    (BUILD, "build.env (read by panopticon-deploy when it builds the web app)"),
    ("paperless", "Paperless compose project (/opt/paperless/.env)"),
]


def example() -> str:
    out = ["# GENERATED by deploy/settings.py from its registry; do not edit by hand (python deploy/settings.py example).",
           "# Copy the groups you need to the files the units read (see deploy/*.service). Plain KEY=value lines:",
           "# no quotes, no `export`, and no trailing # comments (systemd keeps them as part of the value).", ""]
    groups = [(f, t) for f, t in FILE_TITLES] + [("secrets.d", "secrets.d/<source>.env (SECRETS_BACKEND=env; root:root 600, one file per source)"),
                                                  ("tool", "single tools"), ("dev", "development only")]
    for key, title in groups:
        rows = [s for s in REGISTRY if (s.file == key or (key == "secrets.d" and s.file.startswith("secrets.d/")))]
        if not rows:
            continue
        out.append(f"## --- {title}")
        last_file = None
        for s in rows:
            if key == "secrets.d" and s.file != last_file:
                out.append(f"# {s.file}")
                last_file = s.file
            if s.desc:
                out.append(f"# {s.desc}" + (f"  [required: {s.required}]" if s.required else ""))
            elif s.required:
                out.append(f"# [required: {s.required}]")
            value = s.default
            commented = "" if (s.required and not s.secret and value) or s.name in ("PUBLIC_URL", "AUTH_MODE", "DEFAULT_TZ", "SECRETS_BACKEND") else "#"
            out.append(f"{commented}{s.name}={value}")
        out.append("")
    return "\n".join(out)


LINE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)=(.*)$")


def check(directory: pathlib.Path) -> list[tuple[str, str]]:
    """Problems found in the env files under directory, as (level, message); level is 'error' or 'warn'."""
    problems: list[tuple[str, str]] = []
    values: dict[str, str] = {}
    files = {"site.env": SITE, "panopticon.env": PORTAL, "llm.env": LLM, "build.env": BUILD, "identity.env": IDENT}
    seen_files = []
    for fname, kind in files.items():
        p = directory / fname
        if p.exists():
            seen_files.append((p, kind))
    sd = directory / "secrets.d"
    if sd.is_dir():
        seen_files += [(p, f"secrets.d/{p.name}") for p in sorted(sd.glob("*.env"))]
    for p, kind in seen_files:
        for no, raw in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if not raw.strip() or raw.lstrip().startswith("#"):
                continue
            m = LINE.match(raw)
            where = f"{p.name}:{no}"
            if not m:
                problems.append(("error", f"{where}: not a KEY=value line"))
                continue
            name, value = m.group(1), m.group(2)
            s = BY_NAME.get(name)
            if s is None:
                problems.append(("error", f"{where}: unknown setting {name}"))
                continue
            if kind != s.file and not (s.file == PORTAL and kind == SITE and not s.secret):
                level = "error" if s.secret and kind == SITE else "warn"
                problems.append((level, f"{where}: {name} belongs in {s.file}, not {kind}"))
            if re.search(r"\s#", value):
                problems.append(("error", f"{where}: {name} has a trailing # comment (systemd keeps it as part of the value)"))
            if value[:1] in "\"'" and value[-1:] == value[:1] and value[:1]:
                problems.append(("warn", f"{where}: {name} is quoted; scripts that read the file keep the quotes"))
            if s.numeric and not value.strip() and name != "MAX_UPLOAD_BYTES":
                problems.append(("error", f"{where}: {name} is empty but must be a number (or removed)"))
            if value.strip():
                values[name] = value.strip()
    mode = values.get("AUTH_MODE", "oidc")
    if mode not in ("oidc", "local", "none"):
        problems.append(("error", f"AUTH_MODE={mode}: must be oidc, local or none"))
    need = ["SESSION_SECRET"] if mode in ("oidc", "local") else []
    if mode == "oidc":
        need += ["OIDC_ISSUER", "OIDC_CLIENT_ID", "OIDC_CLIENT_SECRET"]
    need += ["ASK_PG_DSN"]
    for n in need:
        if n not in values:
            problems.append(("error", f"missing required setting {n}"))
    if "LLM_ALLOWED_HOSTS" not in values:
        problems.append(("warn", "LLM_ALLOWED_HOSTS is not set: every model call will be refused"))
    if mode == "none":
        problems.append(("warn", "AUTH_MODE=none: anyone who can reach the site has full access"))
    if mode == "oidc" and not values.get("ALLOWED_GROUPS"):
        problems.append(("warn", "ALLOWED_GROUPS is empty: anyone the identity provider authenticates is admitted"))
    return problems


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "example":
        sys.stdout.write(example())
        return 0
    if cmd == "names":
        print("\n".join(s.name for s in REGISTRY))
        return 0
    if cmd == "check":
        directory = pathlib.Path(argv[2] if len(argv) > 2 else "/etc/panopticon")
        problems = check(directory)
        for level, msg in problems:
            print(f"{level}: {msg}")
        errors = [p for p in problems if p[0] == "error"]
        print(f"{len(errors)} errors, {len(problems) - len(errors)} warnings in {directory}")
        return 1 if errors else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
