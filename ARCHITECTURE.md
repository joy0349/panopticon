# Architecture

```mermaid
flowchart LR
    subgraph SRC["Sources"]
        direction TB
        EXP["Exports dropped in the inbox<br/>(Takeout, Meta, LinkedIn, ...)"]
        DEV["Phone and PC clients<br/>(per-device tokens)"]
        APIS["Services polled by timers<br/>(Immich, Paperless, Jellyfin, ...)"]
        COL["v1 collectors"]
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

* **Ingest.** Manual exports (Google Takeout, Instagram/Meta, LinkedIn, Discord, Amazon, PST) are dropped in an
  inbox and classified by the router, which starts `importers/run.py`. Live sources post to `/api/ingest/*`
  with per-device tokens (the Android and Windows clients) or are polled by timers (`panopticon-pull@*`,
  TickTick, Spotify, Dropbox, weather).
* **Storage.** Everything personal lives in PostgreSQL plus Parquet/DuckDB files on encrypted storage. Services
  run as separate system users (`collector` writes, `portal` reads and serves, `panopticon_ask` is read-only).
* **Analysis.** Hourly jobs derive visits, daily series, insights, patterns and weekly/monthly digests. The
  analysis itself uses no model; digests and Ask use the local model through the guarded client in `llm.py`.
* **Ask.** A tool-using loop (SQL over curated views, word and meaning search, record reads) limited to a few
  steps; safety is enforced by database roles and DuckDB settings, not by string checks.
* **Front end and sign-in.** A single-page app; the API checks the session itself (`AUTH_MODE`: OIDC, local
  login page, or none) and Caddy asks it (`/api/auth/verify`) before serving anything.
* **Time zones.** The UI, analysis and SQL views use `DEFAULT_TZ` and the `panopticon.tz` database setting.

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
