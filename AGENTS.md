[← README](README.md)

# Runbook for coding agents (and humans in a hurry)

How this repository is built, the rules it follows, and why. Read it before changing code. It is written for
agentic coding tools (Claude Code, Codex, Cursor and similar) and is the single place those conventions live;
[README.md](README.md) is the overview and [ARCHITECTURE.md](ARCHITECTURE.md) is the data flow.

**Contents:** [1 What this is](#1-what-this-system-is) · [2 Hard rules](#2-hard-rules-do-not-break-these) · [3 Repository map](#3-repository-map) · [4 Decisions](#4-architectural-decisions-and-why) · [5 Conventions](#5-conventions) · [6 Recipes](#6-recipes) · [7 Deploying](#7-deploying-generic) · [8 Done checklist](#8-before-you-call-it-done) · [9 Pitfalls](#9-pitfalls) · [10 When unsure](#10-when-unsure)

## 1. What this system is

One person's personal-data platform on their own hardware. Sources are imported into one PostgreSQL database;
a FastAPI backend serves a React single-page app; a **local** language model answers questions (Ask) and writes
digests. The data is the most sensitive thing the author owns, so every decision below favours **safety over
convenience**, then **idempotence**, then features.

> [!IMPORTANT]
> **Hands-off first.** Favour automated sources and infrequent exports. Do not add features that need the user to
> log something daily (mood, journal, habits, check-ins), and do not add sources whose only input is manual entry.
> When two designs fit, choose the one that asks the user to do less.

## 2. Hard rules (do not break these)

> [!IMPORTANT]
> These ten rules protect one person's most sensitive data. A change that breaks one is wrong, however well it
> works; do not loosen a guard to make a test pass.

1. **Personal data never leaves the machine** except through the guarded model client. Do not add telemetry,
   analytics, CDN scripts, external fonts or third-party calls. The only outbound calls today are the weather
   lookup (position rounded to ~10 km) and whatever a source you configure points at.
2. **Model calls go through `importers/llm.py`** (the deploy installs the one file for both the API and the importers). The
   guard is fail-closed: `LLM_ALLOWED_HOSTS` is required and is never derived from `LLM_URL`; redirects are
   refused; the key may see only the configured models. Never call a model with `requests` or `urllib`
   directly, never add an external provider, never loosen the guard to make a test pass.
3. **Ask runs as `panopticon_ask`**, a read-only role (`default_transaction_read_only`, 20 s timeout) that can
   read only the curated `ask` views, and DuckDB is opened read-only with external access off. Safety comes
   from roles and settings, not from string checks on SQL. Do not widen the role or add a string filter as a
   substitute.
4. **Nothing site-specific in code or docs.** Host names, addresses, time zones, coordinates, model names,
   user names and paths are environment variables with neutral defaults, listed in `.env.example`. Test data is
   synthetic (`alice`, `example.test`, `192.168.50.x`, `555` numbers, coordinates 40.0 / -75.0).
5. **No secrets in the repo, logs, tests or chat.** Never print an env file, a token or a key. Check that a
   secret works by status code or length only.
6. **Default deny.** Every `/api/` route requires a session except `/api/auth/*` and `/api/ingest/*` (which
   use per-device tokens). A new route needs no extra work to be protected; do not add exceptions.
7. **Importers are idempotent.** Re-importing a later, overlapping export must add nothing. Use stable dedupe
   keys; never rely on "run once".
8. **Unknown beats wrong.** When an importer cannot tell whose export it is, or a value looks implausible, store
   nothing or `NULL` rather than guess.
9. **Web and session safety.** Sign-out is `POST`; state-changing routes check `Origin`; the caller's address is `localauth.client_address(request)` (never read `X-Forwarded-For` yourself); a file read out of an export archive goes through `parsers.read_member`; an upload belongs to the user who started it.
10. **Run the leak scan and tests before proposing a push** (section 8). The repository is public.

## 3. Repository map

| Path | Role |
|---|---|
| `api/app.py` | App, auth, session middleware, and one `register(app, ...)` call per feature module |
| `api/<feature>.py` | One module per feature; each exposes `register(app, ...)` and owns its routes |
| `api/localauth.py` | Local login: scrypt hashes, throttling, the `panopticon-user` CLI |
| `importers/` | Jobs run by systemd timers or the router. Pure parsers (`takeout`, `meta`, `discord`, `linkedin`, `amazon`, `pst`, `spotify`) plus pullers (`pull`, `netsources`, `ticktick`, ...) |
| `importers/run.py` | Ingestion pass: phone sweep, then router, then importers per manifest row |
| `router/router.py` | Classifies an uploaded file into a *kind* |
| `sql/schema.sql` | The whole schema, roles, grants and `ask` views; idempotent |
| `web/src/pages` | One file per page; `nav.ts` defines the menu; `api.ts` the typed client |
| `deploy/` | systemd units/timers, `panopticon-deploy`, `Caddyfile`, secrets library, Paperless compose |
| `pipeline/` | The older path: collectors to Parquet, dbt (`analytics/`) to DuckDB marts |
| `clients/` | Android (Kotlin) and Windows (PowerShell) companions |
| `deploy/settings.py` | The registry of every environment variable; `.env.example` is generated from it (`python deploy/settings.py example`). Add settings there, never read an undeclared variable |
| `ci/`, `.github/` | The checks CI runs (`check_no_skips.py`, `schema_test.sh`, `shellcheck.sh`, `gitleaks.sh`, `smoke.sh`, `fresh_install_check.py`), workflows, Dependabot |
| `deploy/migrations/` | One-off host migrations, run by hand before `panopticon-deploy` (see the `Upgrade` lines in CHANGELOG.md) |
| `deploy/panopticon-bootstrap` | Clean Debian host to a working install; safe to run again |
| `docs/` | `SOURCES.md` (per-source data, secrets and Ask visibility: update it with every source), `OPERATIONS.md` (requirements, backup, restore, upgrade, troubleshooting), `API.md` (ingest contract, pinned by `tests/test_ingest_contract.py`), `api-routes.txt` (route snapshot: regenerate with `python tests/test_api_surface.py --write`) |
| `tests/` | `unittest`, stdlib only, synthetic data |

## 4. Architectural decisions and why

| Decision | Reason |
|---|---|
| One PostgreSQL database (PostGIS, pgvector) as the system of record; DuckDB only for analytic marts | One place to back up, one set of roles. DuckDB is read-only from the portal. |
| Three DB roles: `collector` (writes ingested data), `portal` (reads and serves, small write set), `panopticon_ask` (read-only views) | Least privilege. A bug in the web tier cannot rewrite history; the model cannot see raw tables. |
| Parsers are **pure** (no database), importers write | Parsers are unit-testable with a synthetic archive and no server. |
| `schema.sql` is one idempotent file, re-applied on every deploy; the `ask` schema is dropped and rebuilt | No migration tool to run or forget. Changes must therefore be additive and safe to re-run. |
| Importers are idempotent via `dedupe` keys | Exports overlap; timers re-run; a crash mid-import must be recoverable. |
| Default-deny session middleware, plus Caddy asking `/api/auth/verify` | One choke point instead of per-route decorators. |
| `AUTH_MODE` = `oidc` / `local` / `none` | Same code path for sessions and CSRF; only how identity is proven differs. `none` exists for private networks and tests. |
| Secrets: portal secrets in env files; per-source secrets via `SECRETS_BACKEND` (`env` or `infisical`) behind one function | Wrappers never learn which backend is used, and the store's own login is stripped from the child's environment. |
| Local model only, guarded client | Personal data goes into prompts. Fail closed beats convenient. |
| Time zone is a setting (`DEFAULT_TZ`, database `panopticon.tz`) | "Local day" drives every chart; SQL views read `current_setting('panopticon.tz')` with `UTC` as fallback. |
| Explicit install list in `panopticon-deploy` | The host runs a copy of selected files, not the repo; a module that is not listed fails on the server (see 6). |
| `systemd` timers, not an in-process scheduler | Each job is a small process with its own failure, log and user. |

## 5. Conventions

**Python.** Python 3.12, type hints with `from __future__ import annotations`, stdlib first, few dependencies
(`api/requirements.txt`, pinned in `requirements.lock`). Parameterised SQL only (`%(name)s`); an identifier
that must be interpolated is validated first. Feature modules take their config from `os.environ` at import
time with a neutral default. Do not add a framework, ORM or task queue.

**API.** Routes live in the feature module inside `register(...)`. Return plain JSON; errors use
`HTTPException`. Read the user from `current_user`. Do not read a secret from the request.

**SQL and schema.** `create ... if not exists`, additive changes, a `grant` line for every new table and
sequence (`collector` insert, `portal` select, and nothing more than needed). Views that the model may read go
in the `ask` schema and must not expose raw secrets or free-form columns the model has no need for.

**Web.** React + TypeScript + Blueprint, one page per file in `src/pages`, data through `useLoad` and `api.ts`.
`tsc -b` must pass. Dates and "today" use the configured zone (`zone.ts`), never the browser's. Render model or
user text through `SafeMarkdown`.

**Shell.** `set -euo pipefail`; no secrets in arguments, `ps` output or `echo`; use `panopticon_secrets_run`
from `deploy/panopticon-secrets.sh` instead of reading a backend directly.

**Line endings.** `.gitattributes` forces LF (CRLF only for `.ps1`). Do not normalise a file you are not
otherwise editing.

**Commits.** Short imperative subject; body says why. One logical change per commit.

## 6. Recipes

### Add an importer for an uploaded export

Do every item that applies. LinkedIn and Discord are the templates.

1. **Parser** `importers/<source>.py`: no database. `export(path, name)` yields `(label, parse)` units, then
   `(None, "not imported: ...")` for what you skip; each `parse()` yields `(table_key, row)` with a stable
   `dedupe` from `parsers.dedupe_key(...)`. Reuse existing tables (`connections`, `messages`, `activity`,
   `contacts`) before adding one. Clean text with `takeout.clean()`, check times with `takeout.plausible()`.
   Add `owner(zf)` when the export says whose it is; return `None` on doubt.
2. **Router** `router/router.py`: a `ZIP_RULES` substring, or an `is_<source>()` function when one filename is
   not distinctive. Add a test that an unrelated archive still classifies as before.
3. **`importers/run.py`**: import the module, add an `IMPORTERS[<kind>]` entry.
4. **`deploy/panopticon-deploy`**: add an `install` line. Forgetting this breaks every import on the server
   with `ImportError`, not just yours.
5. **Schema** only when no table fits: table, indexes, grants; stay idempotent.
6. **People** (when the source names other people): identifier kind, `address_key()`, a `<source>_people()` and
   group in `api/people.py`, its rank and listing kinds, `web/src/pages/People.tsx`, and the `ask.messages`
   mapping in `schema.sql`.
7. **Sources page**: `EXPORTS` in `api/extras.py` for manual exports, or `SOURCES` in `api/sources.py` for a
   source that arrives by itself; plus a guide entry in `web/src/components/SourceGuide.tsx`. A source is not
   finished until it appears here and in People.
8. **Tests** `tests/test_<source>.py`: a synthetic archive, a stable-dedupe test, a "not this kind" test, and a
   "sensitive fields are never read" test where relevant; cases in `test_people.py` and `test_sources.py`.
9. **Config** through env variables only, listed in `.env.example`.
10. **Optional analytics path**: `pipeline/collectors/<source>/` plus dbt models, only when the data should
    reach the DuckDB marts.
11. Decide, and say so in the change: the person detail's "latest message", `ask.people` columns, `analyze.py`
    metrics, `ask.py` totals.
12. **Sensitive source (dating, health, anything the owner would not want a model to read):** give it its own
    table, not `messages`, `connections` or `people`, so no existing view, search or embedding reaches it; add no
    `ask` view; filter its daily series out of `ask.daily` (`where metric not like 'name\_%'`); keep it in
    `ANALYTICS_ONLY`; and add a test that its fields are never stored. Hinge is the template
    (`importers/hinge.py`, `tests/test_hinge.py`). Add a row to `docs/SOURCES.md`.

### Add a polled (API) source

GitHub (`importers/github.py`) is the template: a puller that reads one account with one token, stores rows
with a `dedupe` key, upserts them and records `pull.note(...)` in `sync_state`.

1. **Importer** `importers/<name>.py` using `pull.client` (GET only, no redirects) or, for a read-only GraphQL
   POST, fixed query texts only. With no secret yet it records "waiting for ..." and exits 0.
2. **Run it:** add `<name>` to the case list and usage text in `deploy/panopticon-pull`, and to its `site.env`
   grep if it takes a URL. In `deploy/panopticon-deploy` add the `install` line **and** `panopticon-pull@<name>.timer`
   to **both** the `systemctl enable` and `systemctl start` lines.
3. **Settings** in `deploy/settings.py`: the secret as `secrets.d/<name>.env` with `secret=True`, any site
   setting as `SITE`; regenerate `.env.example`. The registry test only counts a name that appears in a
   **tracked** file, so `git add` the new importer before running the tests.
4. **Schema:** table, grants (`collector` select, insert, update; `portal` select), and an `ask` view (or none, see
   12 above). Re-run `ci/schema_test.sh apply-twice` with `ASK_SURFACE_OUT=sql/ask-surface.txt` and commit the
   snapshot.
5. **Metrics** (optional): a query in `importers/analyze.py` `database_series`, entries in `api/dailystats.py`
   `METRICS` (and `ANALYTICS_ONLY`), `api/ask.py` `TOTALS`, a group in `web/src/pages/Analytics.tsx`, the metric
   names in the `ask.daily` comment, and a freshness line in `analyze.py`.
6. **Sources page:** a `SOURCES` row in `api/sources.py` (query, cadence, `sync_state` name).
7. **Tests** with a fake client (see `tests/test_github.py`), and a row in `docs/SOURCES.md`.

### Add an API route or page

New file `api/<feature>.py` with `register(app, ...)`, one call in `app.py`, a test with a fake `FastAPI`
(see `tests/test_sources.py`), then `web/src/pages/<Page>.tsx`, a route in `App.tsx` and an entry in
`nav.ts`.

### Change the schema

Edit `sql/schema.sql` only. Make it additive and re-runnable, add grants, apply it twice to a scratch
database to prove idempotence, and mention an **Upgrade** line in `CHANGELOG.md` if operators must act.

### Add or change a setting

Read it with `os.environ.get("NAME", "<neutral default>")`, document it in `.env.example`, and if it is a
secret put it in the right file (portal, `llm.env`, or a per-source secret), never in `site.env`.

## 7. Deploying (generic)

1. Take a backup of the installed tree before changing it.
2. Ship only the files you changed; **diff each against the server copy first**. A diff that shows more than
   your edit means someone else deployed from another tree.
3. Keep each file's line endings.
4. Run `deploy/panopticon-deploy [--install]` as root. It installs the listed files, applies the schema,
   builds and swaps in the web app, and restarts services.
5. A host that has never run Panopticon: `deploy/panopticon-bootstrap` (it calls `panopticon-deploy --install`). A
   rename or other one-off change ships as a script in `deploy/migrations/`: dry run first, then apply.
6. Verify without touching data: services active, `journalctl -p warning` quiet, expected endpoints return
   200/401 as before, a synthetic archive classifies and yields its units, then delete the synthetic files.
7. Never leave data dumps or exports on unencrypted storage or in a temp directory.

## 8. Before you call it done

> [!TIP]
> The same checks run in CI; a green run locally means a green run there.

```bash
ruff check .
python ci/check_no_skips.py                    # all tests; a skipped test fails (needs psycopg and tzdata)
bash ci/run_collector_tests.sh
bash ci/shellcheck.sh                         # needs shellcheck
bash ci/schema_test.sh apply-twice            # needs PostgreSQL 17 with PostGIS and pgvector
cd web && npx tsc -b && npm run build         # type-check and build
```

After a change to a view in the `ask` schema, refresh `sql/ask-surface.txt`; after a route change, `docs/api-routes.txt`.

Also: run a secret scanner (for example `gitleaks git .` and `gitleaks dir .`) and a search for site-specific
strings (names, hosts, addresses, coordinates, tailnet or domain names). Both must be clean before anything
is pushed. Update `CHANGELOG.md` and `VERSION` for a release; tag `vX.Y.Z`.

## 9. Pitfalls

* **Forgot the `install` line.** The module exists in the repo but not on the server.
* **New file not `git add`ed.** `tests/test_settings_registry.py` reads tracked files, so a setting used only by an
  untracked file looks "never referenced".
* **Direct reads that skip an `ask` view.** `api/ask.py` reads `daily_series` straight from the portal
  connection; a hidden metric must also be skipped there (see the `hinge_` guard in `measures()`).
* **Before the first public push:** enable private vulnerability reporting (repository Settings, Code security),
  which `SECURITY.md` tells reporters to use.
* **Windows tooling.** Tests need `tzdata` and `psycopg`; without them some tests error or skip (expected
  there, not in CI on Linux).
* **Time zones in SQL.** Do not hard-code a zone literal; use the `panopticon.tz` setting expression.
* **systemd `EnvironmentFile`.** JSON values need single quotes; plain `KEY=value` otherwise, no `export`.
* **Caddy placeholders.** `{$VAR:default}`; the unit that runs Caddy must also read `site.env`.
* **Model names change.** They are settings (`LLM_MODEL`, `LLM_ASK_MODEL`, ...), not code.
* **Do not "fix" the guard.** If a model call is refused, set the allow-list; do not bypass it.

## 10. When unsure

> [!CAUTION]
> Prefer the smaller, reversible change; keep data on the machine; ask before anything that publishes,
> deletes data, widens a database grant, or changes who can sign in.
