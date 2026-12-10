<div align="center">

# Panopticon

**A self-hosted personal-data platform: your messages, mail, location, health, photos, money and documents in one
database you run, with a private AI that answers questions from your own records.**

[![CI](https://github.com/joy0349/panopticon-self/actions/workflows/ci.yml/badge.svg)](https://github.com/joy0349/panopticon-self/actions/workflows/ci.yml)
[![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue.svg)](LICENSE)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776ab.svg)
![PostgreSQL 17](https://img.shields.io/badge/PostgreSQL-17-336791.svg)
![Self-hosted](https://img.shields.io/badge/self--hosted-no%20cloud-2ea44f.svg)

[Quick start](#quick-start) ·
[Operating it](docs/OPERATIONS.md) ·
[Features](#features) ·
[Sources](docs/SOURCES.md) ·
[Architecture](ARCHITECTURE.md) ·
[Contributing](CONTRIBUTING.md) ·
[Security](SECURITY.md)

</div>

---

Panopticon pulls your own data (messages, mail, calendar, location, health, photos, bank transactions, screen
time, documents) into one PostgreSQL database, and gives you a portal to browse it: a timeline, a map, analysis,
and an **Ask** page where a *local* language model answers questions from your records.

Built for one person on their own hardware. Your data stays on the machine. The only outbound calls are the
weather lookup (position rounded to ~10 km) and the cloud sources you choose to connect (for example GitHub,
Spotify, Dropbox, SimpleFIN); each does nothing until you configure it. Model calls go only to hosts you allow.

> [!NOTE]
> **Status: the author's working system, published as-is.** The core (database, portal, importers) installs on a
> plain Debian host with one command. Immich, Paperless-ngx and a local model server are optional and are only
> needed for photos, documents and Ask; expect to adapt paths and units for them. Support is best-effort by one
> person; there is no support service.

> [!IMPORTANT]
> **Hands-off by design.** Panopticon is for data that arrives on its own or in occasional bulk: exports you drop
> in now and then (a yearly Takeout, a Hinge or Instagram archive) and sources that sync in the background
> (GitHub, bank feeds, location, health, photos). It deliberately has **no daily logging**: no mood tracker, no
> journal prompts, no check-ins. If a source needs you to type something every day, it does not belong here.

## Contents

- [Features](#features)
- [Quick start](#quick-start)
- [Choose before you deploy](#choose-before-you-deploy)
- [Security notes](#security-notes)
- [Repository layout](#repository-layout)
- [Documentation](#documentation)
- [AI use disclosure](#ai-use-disclosure) · [Versions](#versions) · [License](#license)

## Features

### Collect

| | |
|---|---|
| **Exports** | Drop a Google Takeout, Instagram/Meta, LinkedIn, Discord, Telegram, Spotify, Amazon, Hinge or PST archive in the inbox (or upload it in the browser); the router picks the importer. Each source, what it stores and whether Ask can see it: [docs/SOURCES.md](docs/SOURCES.md). |
| **Live sources** | Immich, Paperless, Jellyfin, Open WebUI, GitHub (your own activity, read with a token), TickTick, Spotify, Dropbox, ActivityWatch, bank transactions (SimpleFIN), mail (Proton Bridge), OwnTracks location, weather, and device presence from Tailscale, Authentik and your router. |
| **Companions** | An Android app (Samsung Health, app use, phone monitor) and a Windows uploader post to the API with per-device tokens. |

### Explore

| | |
|---|---|
| **Overview, Timeline, Map** | One daily story across sources. Visits and trips are derived from location, photos, transactions and mail. |
| **People** | The same person merged across channels, with aliases and mentions. |
| **Face search** | Find a person across your Immich library. |
| **Documents** | Paperless documents with extracted fields; mail attachments are filed automatically. |
| **Spending, Health, Tasks** | Categorised transactions, recurring charges and receipts read from documents; Samsung Health series and daily stats; TickTick tasks. |

### Understand

| | |
|---|---|
| **Ask** | A language model **you run** answers questions with read-only SQL, keyword and meaning search, and record reads, showing its steps and sources. |
| **Patterns, Analytics, digests** | Hourly insights and patterns; weekly and monthly digests. |

### Run

| | |
|---|---|
| **Private by design** | Sign in with OIDC, a local login page, or not at all; model calls only go to hosts you allow; Ask can only read curated views. |
| **Observable** | A Sources page shows freshness for every source; there is a device list and an access log. |
| **Configurable** | Secrets in env files or Infisical; time zone, URLs and model names are all settings. |

## Quick start

On a clean **Debian 13** host (the tested one; Ubuntu 24.04 or newer should work but is untested), as root, from a
checkout of this repository:

```bash
deploy/panopticon-bootstrap --url https://panopticon.example.com --tz Europe/Berlin --admin you
```

The script:

1. installs PostgreSQL with PostGIS and pgvector, Caddy, Python and Node;
2. creates the users and directories;
3. writes `/etc/panopticon/*.env` (sign-in by a local login page, no model server yet);
4. deploys, and prints a first password **once**.

Then put a TLS front in front of `127.0.0.1:8081` (an `http://localhost:8081` address works for a try-out). Ask
and the digests stay off until you set the `LLM_*` settings. Other sources are configured in
`/etc/panopticon/site.env` and the secrets folder; see [`.env.example`](.env.example).

<details>
<summary><b>By hand, or to upgrade</b></summary>

Copy the repository to `/opt/panopticon/src`, create the env files from `.env.example`, then run
`deploy/panopticon-deploy [--install]` as root. It installs the API, importers and units, applies
`sql/schema.sql`, builds the web app and restarts the services.

</details>

<details>
<summary><b>Front end only</b></summary>

```bash
cd web && npm ci && npm run dev
```

Point `PANOPTICON_URL` / `PANOPTICON_COOKIE` in `web/.env.local` at a live API.

</details>

## Choose before you deploy

| Setting | Options | Note |
|---|---|---|
| **Sign-in** (`AUTH_MODE`) | `oidc` (default), `local` login page, `none` | With `none`, anyone who can reach the site has full access to all your data. With `oidc`, an empty `ALLOWED_GROUPS` admits anyone the provider authenticates. |
| **Secret storage** (`SECRETS_BACKEND`) | `env` files (default), Infisical | Details: [ARCHITECTURE.md](ARCHITECTURE.md#sign-in). |

## Security notes

> [!WARNING]
> Personal data goes into model prompts. Read this section before you point Panopticon at anything.

- **Language model guard.** `importers/llm.py` (the deploy installs it next to the API too) refuses any host not
  in `LLM_ALLOWED_HOSTS` (required; unset means no model call is made), follows no redirects, and refuses to run
  if the API key can see models other than the configured ones. Do not put an external provider behind your
  model server.
- **Ask SQL** runs as a separate read-only database role over curated views; DuckDB is opened read-only with
  external access disabled.
- **Tokens.** Per-source tokens live in the secrets backend, one folder per source, and a job receives only its
  own. Give each the narrowest scope that works. The GitHub sync only reads, but a classic token needs the `repo`
  scope to see private repositories, and that scope can also write; use a fine-grained read-only token if you
  can. Sensitive sources are kept out of Ask on purpose (Hinge is counts only and has no Ask view); the list is
  in [docs/SOURCES.md](docs/SOURCES.md).
- The Samsung Health Data SDK (`.aar`) is not included and not redistributable; see
  [`clients/android/README.md`](clients/android/README.md).

Report vulnerabilities privately: [SECURITY.md](SECURITY.md).

## Repository layout

| Path | What |
|---|---|
| `api/` | FastAPI backend, one module per feature |
| `importers/`, `router/` | Ingestion jobs (systemd timers) and the inbox router that picks the importer for an upload |
| `sql/schema.sql` | PostgreSQL schema, roles and the read-only `ask` views (idempotent) |
| `web/` | React + TypeScript + Vite + Blueprint front end |
| `deploy/` | systemd units, `panopticon-deploy`, `panopticon-bootstrap`, Caddyfile, Paperless compose |
| `pipeline/` | Collectors, dbt project and helper scripts that build the DuckDB marts |
| `clients/android/`, `clients/windows/` | Phone companion; PC uploader and connect scripts |
| `ci/`, `.github/` | The checks CI runs (also runnable locally; see [CONTRIBUTING.md](CONTRIBUTING.md)), workflows and Dependabot |
| `tools/face-bench/` | Scripts that put the face recogniser Panopticon expects into Immich (and undo it) |
| `docs/` | Reference documents, listed below |
| `tests/` | `python -m unittest discover -s tests` (stdlib, synthetic data) |

## Documentation

| Read | For |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | The data flow, sign-in modes, secret storage, and where everything lives on the host (paths, users, units) |
| [docs/OPERATIONS.md](docs/OPERATIONS.md) | Requirements, backup, restore, upgrade and troubleshooting |
| [docs/SOURCES.md](docs/SOURCES.md) | Every source: how it arrives, what is stored, whether Ask can see it |
| [docs/API.md](docs/API.md) | The device ingest contract (`api-routes.txt` pins the route list) |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Checks to run before a pull request |
| [AGENTS.md](AGENTS.md) | Rules and recipes for coding agents (and humans in a hurry) |
| [SECURITY.md](SECURITY.md) | Reporting a vulnerability; running it safely |
| [CHANGELOG.md](CHANGELOG.md) | What changed, and what needs action when upgrading |

## AI use disclosure

This project was built with heavy use of AI coding assistants (Anthropic's Claude, through Claude Code), which
wrote much of the code, tests and documentation under the author's direction and review. The author runs it on
their own data, but you should read and test anything before trusting it with yours, especially the sign-in,
secrets and language-model guard code. At run time the optional features (Ask, digests, document and receipt
reading) call a language model that you host yourself.

## Versions

SemVer; the current version is in [`VERSION`](VERSION), and [CHANGELOG.md](CHANGELOG.md) lists what changed and
what needs action when upgrading. Releases are tagged `vX.Y.Z`.

## License

[GNU AGPL-3.0](LICENSE).
