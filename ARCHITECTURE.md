[← README](README.md)

# Architecture

How the pieces fit together, and where they live on the host.

**Contents:** [Data flow](#data-flow) · [The pieces](#the-pieces) · [What Ask can reach](#what-ask-can-reach) · [Daily measures](#daily-measures) · [Upgrades](#upgrades) · [Sign-in](#sign-in) · [Secrets](#secrets) · [On the host](#on-the-host)

## Design principle: hands-off

The priority is data that needs no daily effort from you, in two kinds:

- **Automated.** Pullers on timers, device companions and location feeds that run in the background.
- **Infrequent exports.** Archives you request and drop in the inbox once in a while; the router does the rest.

Daily manual logging (mood tracking, journals, habit check-ins) is out of scope. It would make the system depend
on your discipline, and gaps in it would quietly distort every pattern and digest. A new source should arrive by
one of the two routes above, with no routine chore attached.

## Data flow

```mermaid
flowchart LR
    subgraph SRC["Sources"]
        direction TB
        EXP["Exports dropped in the inbox<br/>(Takeout, Meta, LinkedIn, ...)"]
        DEV["Phone and PC clients<br/>(per-device tokens)"]
        APIS["Services polled by timers<br/>(Immich, Paperless, Jellyfin, ...)"]
        COL["Older collectors<br/>(pipeline/)"]
    end

    subgraph ING["Ingest"]
        direction TB
        ROUTER["router/router.py"]
        IMP["importers/*.py"]
        DBT["dbt (pipeline/analytics)"]
    end

    subgraph STORE["Storage"]
        direction TB
        PG[("PostgreSQL<br/>panopticon")]
        DUCK[("DuckDB / Parquet marts")]
    end

    subgraph SERVE["Serving"]
        direction TB
        CADDY["Caddy<br/>(asks /api/auth/verify)"]
        API["api/app.py<br/>FastAPI"]
        WEB["web/<br/>React SPA"]
    end

    EXP --> ROUTER --> IMP
    APIS --> IMP
    DEV -->|"/api/ingest/*"| API
    COL --> DBT --> DUCK
    IMP --> PG
    PG --> JOBS["Analysis timers<br/>(visits, insights, digests)"] --> PG
    PG --> API
    DUCK --> API
    API --> WEB
    CADDY --> API
    WEB -. "browser" .-> CADDY
    API -. "guarded client" .-> LLM["Local model server"]
```

## The pieces

| Piece | What it does |
|---|---|
| **Ingest** | Manual exports (Google Takeout, Instagram/Meta, LinkedIn, Discord, Telegram, Spotify, Amazon, Hinge, PST) are dropped in an inbox and classified by the router, which starts `importers/run.py`. Live sources post to `/api/ingest/*` with per-device tokens (the Android and Windows clients) or are polled by timers (`panopticon-pull@*` for Jellyfin, Open WebUI, GitHub and the network sources; TickTick, Spotify, Dropbox, weather). Every source is listed with its secrets and Ask visibility in [docs/SOURCES.md](docs/SOURCES.md). |
| **Storage** | Everything personal lives in PostgreSQL plus Parquet/DuckDB files on encrypted storage. Services run as separate system users (`collector` writes, `portal` reads and serves, `panopticon_ask` is read-only). |
| **Analysis** | Hourly jobs derive visits, daily series, insights, patterns and weekly/monthly digests. The analysis itself uses no model; digests and Ask use the local model through the guarded client in `llm.py`. |
| **Ask** | A tool-using loop (SQL over curated views, word and meaning search, record reads) limited to a few steps; see the diagram below. |
| **Front end and sign-in** | A single-page app; the API checks the session itself (`AUTH_MODE`: OIDC, local login page, or none) and Caddy asks it (`/api/auth/verify`) before serving anything. |
| **Time zones** | The UI, analysis and SQL views use `DEFAULT_TZ` and the `panopticon.tz` database setting. |

## What Ask can reach

Safety is enforced by database roles and DuckDB settings, not by string checks on the SQL. What Ask can read is
exactly the `ask` views; a source with no view (Hinge) or filtered out of `ask.daily` is invisible to it.

```mermaid
flowchart LR
    Q["Your question"] --> LLM["Local model<br/>(guarded client)"]
    LLM -->|"SQL tool"| ROLE["panopticon_ask<br/>read-only role"]
    ROLE --> VIEWS["ask.* views only"]
    LLM -->|"DuckDB tool"| DK["DuckDB<br/>read-only, no outside access"]
    LLM -->|"search, record reads"| HELP["API search helpers"]
    ROLE -. "cannot read" .- HIDDEN["Raw tables, secrets,<br/>hinge_events"]
```

## Daily measures

`importers/analyze.py` (hourly) counts each source's records per local day into `daily_series`.
`api/dailystats.py` names, groups and gives units to every measure. The Analytics page draws them by family,
and `ask.daily` exposes them to Ask (minus filtered sources). A new measure needs an entry in each.

```mermaid
flowchart LR
    SRC["Importers and pullers"] --> TBL[("Source tables")]
    TBL --> AN["analyze.py<br/>(hourly)"]
    AN --> DS[("daily_series")]
    DS --> PAGE["Analytics page"]
    DS --> INS["Insights and digests"]
    DS --> ASKD["ask.daily<br/>(minus hidden sources)"]
```

## Upgrades

`schema.sql` is additive and re-applied on every deploy, so most upgrades need nothing. A change that cannot be
additive ships as `deploy/migrations/NNNN-*.sh` (dry run, then apply, then optionally finish or roll back) and an
**Upgrade** line in [CHANGELOG.md](CHANGELOG.md). `panopticon_meta` records the deployed release and
`GET /api/version` returns it.

## Sign-in

`AUTH_MODE` selects how people sign in. All modes share one signed session cookie (`SESSION_HOURS`, default
12) and the same default-deny middleware. `COOKIE_SECURE=0` is needed only for plain-http local tests.
Devices (phone app, PC uploader, OwnTracks) use per-device tokens from the Devices page in every mode.

| Mode | What it is | Use it when |
|---|---|---|
| `oidc` (default) | OpenID Connect, authorization code + PKCE. Authentik is the tested provider; any provider with an issuer URL, client id and secret should work. Needs `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `SESSION_SECRET`. `ALLOWED_GROUPS` limits who may enter and needs a `groups` claim. | You already run an identity provider. |
| `local` | Login page served by the API. Users and scrypt hashes live in the `local_users` table; manage them with `panopticon-user add NAME` (also `passwd`, `remove`, `disable`, `enable`, `list`). Failed attempts are throttled per user name and per address. Needs `SESSION_SECRET`. | One or a few people, no identity provider. Serve over HTTPS. |
| `none` | No sign-in; every request is one built-in user. | A private network, or a proxy that already authenticates. |

## Secrets

The portal's own secrets (`/etc/panopticon/panopticon.env`, `llm.env`: OIDC client secret, session key,
database passwords, model key) are plain env files read by systemd. Per-source secrets (API keys, tokens) come
from `SECRETS_BACKEND`:

| Backend | Where |
|---|---|
| `env` (default) | `/etc/panopticon/secrets.d/<source>.env`, `root:root 600`, `KEY=value` lines. One file per source, so a job receives only its own. |
| `infisical` | Folder `/<source>` in env `prod`, via a machine identity whose login is in `/etc/panopticon/identity.env` (`pipeline/scripts/panopticon-set-identity`). |

Every wrapper (`panopticon-pull`, `-ticktick`, `-immich-secret`, the `panopticon-*` pipeline scripts) goes through one function,
`deploy/panopticon-secrets.sh` (`panopticon_secrets_run <source> -- command`), which also keeps the secret
store's own login out of the command's environment. `.env.example` lists the names each source expects.

## On the host

Where `panopticon-deploy` puts things on the host. These paths are fixed; they are part of what an upgrade may
rely on, so a change to one needs a migration (see [CHANGELOG.md](CHANGELOG.md)).

### Users and database roles

| User | Runs | Notes |
|---|---|---|
| `portal` | `panopticon-api.service` | System user, home `/var/lib/panopticon`, no login shell |
| `collector` | The importer, puller and analysis timers | Owns the per-source state directories below; supplementary group `analytics` reads the gold tables |
| `analytics` | The nightly dbt and DuckDB pipeline | Owns `/srv/local/gold`, `/srv/local/silver` and the scratch and staging folders |

Database roles (created by `sql/schema.sql`): `panopticon_ask` is read-only and sees only the curated `ask` views.

### Paths

| Path | Contents |
|---|---|
| `/opt/panopticon/` | Installed code: `api/`, `importers/`, `router/`, the web build and the Python `venv/` |
| `/opt/panopticon/src/` | The repository checkout the deploy script installs from |
| `/etc/panopticon/` | `panopticon.env` (required), `site.env`, `llm.env`, `secrets.d/` (mode 700). Group `portal`, mode 750 |
| `/var/lib/panopticon/` | `portal` home; `trigger/upload-done` is touched after an upload so the router runs |
| `/var/lib/panopticon-spotify/`, `/var/lib/panopticon-drive/` | OAuth state, `collector` only, mode 700 |
| `/run/panopticon-immich/` | Immich credentials rendered at service start (tmpfs, not kept) |
| `/usr/local/sbin/panopticon-*` | Operator commands: `panopticon-user`, `panopticon-pull`, `panopticon-ticktick`, the connect helpers |
| `/etc/caddy/` | The reverse proxy config from `deploy/Caddyfile` |
| `/srv/personal-data/` | The data: `bronze/` (raw uploads and archives, `bronze/inbox/{incoming,complete,failed}`), `phone/`. Should be encrypted storage. Holds the `.panopticon-mounted` marker (see below) |
| `/srv/local/` | Rebuildable data: `gold/` (the DuckDB marts), `silver/`, `scratch/`, `staging/`, and the built web app under `portal/` |

> [!IMPORTANT]
> `/srv/personal-data/.panopticon-mounted` is a marker file, not data. Jobs refuse to run without it, so an
> unmounted encrypted disk is never written to the wrong place. Keep it on the encrypted volume.

### Units

`panopticon-api.service` listens on `127.0.0.1:8090` behind Caddy, which terminates TLS. The rest are
`panopticon-<job>.service` plus a `.timer` (or `.path` for the router): analyze, digest, docread, drive, faces,
maildocs, maildocs-send, meaning, net-* (tailscale, authentik, gateway), nightly, paperless-backup, phone,
receipts, router, spotify, ticktick, visits, weather, and the templated `pull@` (jellyfin, openwebui, github, ...).
List them with:

```bash
systemctl list-timers 'panopticon-*'
```

### Settings

Every environment variable is declared in `deploy/settings.py`; `.env.example` is generated from it, and the
check below validates the env files in a directory (default `/etc/panopticon`).

```bash
python deploy/settings.py check /etc/panopticon
```

### Fresh host

`deploy/panopticon-bootstrap` creates everything above on a clean Debian 13 host (the tested one; Ubuntu 24.04+ should work but is untested): the users `collector`, `analytics` and `portal`, `/srv/personal-data` with the `.panopticon-mounted` marker, `/srv/local` and the env files. It then runs `panopticon-deploy --install`. It is safe to run again: existing env files are kept.
