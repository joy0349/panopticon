[← README](README.md)

# Changelog

Versions follow [SemVer](https://semver.org/). While the major version is 0, a minor bump (0.x.0) can need
action from you (a new required setting, a schema change, a renamed unit, a changed default); a patch bump is
fixes and docs. Every entry that needs action has an **Upgrade** line. The schema is idempotent:
`deploy/panopticon-deploy` re-applies `sql/schema.sql` on every deploy.

The Android app (`clients/android`) has its own `versionName`.

> [!TIP]
> Upgrading? Read the **Upgrade** lines between your version and the newest one, top to bottom.

## 1.1.0 - 2026-12-17

- **Spending** is now an overview (this month against last, a usual month, top payees, recurring charges, weekday and size habits) and the new **Transactions** page lists every bank line with filters in the address, receipts merged in as "Receipt only" rows, a detail view and CSV export. New routes `GET /api/transactions`, `/api/transactions.csv`, `/api/transactions/{txn_key}`; `GET /api/spending` no longer returns `transactions` or `unmatched`. No schema change, nothing to do on upgrade.
- **`INSTAGRAM_ACCOUNTS`** (site setting, optional): the Dropbox pickup takes only these Instagram accounts (comma separated) and leaves other accounts' folders untouched; empty keeps the old behaviour (all accounts).

## 1.0.0 - 2026-12-10

First stable release. The paths, unit names, settings and ingest contract are now stable: a change to one will need a migration and an **Upgrade** line.

**Upgrade (everything below, in this order):**
1. If the host still uses the old `life` names, run `deploy/migrations/0001-rename-life.sh` (dry run, then `--apply`) before `panopticon-deploy`. A new host does not need it.
2. Run `panopticon-deploy`. The schema changes are additive and applied by it (`hinge_events`, `github_events`, `panopticon_meta`, `devices.scopes`, the `ask.github` view); nothing else to do.
3. Optional: put `GITHUB_TOKEN` in the secrets folder `github` to start the GitHub sync (the Sources page says "waiting" until then). Set `IMMICH_DB_USER` only if you renamed the Immich read-only role.

### Added
- Documentation: `docs/OPERATIONS.md` (requirements, backup, restore, upgrade, troubleshooting), `docs/SOURCES.md` (every source and whether Ask sees it), a design principle in `ARCHITECTURE.md` (automated sources and infrequent exports; no daily manual logging), and the host layout under "On the host" in `ARCHITECTURE.md`.
- GitHub activity (`importers/github.py`, `panopticon-pull@github`, hourly): your commits per repository per day, pull requests opened and merged, issues, reviews, comments, stars given and repositories created, read as the token's own account through GraphQL (fixed read-only queries). Repository names and titles are kept and visible to Ask (`ask.github`); eight `github_*` daily series on Analytics. Needs `GITHUB_TOKEN` in the secrets folder `github`; until then the Sources page says it is waiting.
- Hinge export importer (`importers/hinge.py`, kind `hinge`): times only of likes, passes, blocks, roses, messages sent and received, and new conversations, in their own `hinge_events` table. No text, names or ids are read. Hinge series and two 90-day rates (like rate, conversations per like) show on Analytics; they are not in any Ask view (`ask.daily` filters `hinge_%`), not in People and not in the insights or digests.
- `deploy/panopticon-bootstrap`: one command turns a clean Debian 13 host into a working install (PostgreSQL with PostGIS and pgvector, Caddy, Python, Node, users, directories, env files, first admin user). `ci/fresh_install_check.py` signs in against it as a stranger would.
- Device tokens can be limited to what they may send (`location`, `phone`, `health`, `activity`): pick them on the Devices page or pass `scopes` to `POST /api/devices`. Existing tokens keep working unchanged (no limit). Schema: `devices.scopes` (additive).
- Map: "Review places" lists every place ever visited, named or not (`GET /api/map/places`), shows them on the map (names as labels, unnamed as hollow rings), filters and searches them, and names them in place.
- `schema.sql` adds `panopticon_meta`; the deploy records the release in it and `GET /api/version` returns it as `deployed`.

### Changed
- The host's old `life` names become `panopticon` names: `/opt/life` to `/opt/panopticon-pipeline`, `/etc/life/identity.env` to `/etc/panopticon/identity.env`, `/var/lib/life` to `/var/lib/panopticon`, `life.duckdb` to `panopticon.duckdb`, the `.life-mounted` marker to `.panopticon-mounted`, the `life-*` scripts and units to `panopticon-*`, the dbt project and profile to `panopticon`, and `LIFE_BIN`, `LIFE_LOCK`, `LIFE_STATUS` to `PANOPTICON_*`.
  **Upgrade:** run `deploy/migrations/0001-rename-life.sh` (dry run first, then `--apply`) as root on the host before `panopticon-deploy`. It keeps the old names until you run `--finish`, and `--rollback` undoes it.
- The migration never overwrites the host's dbt `profiles.yml` (it holds the site's connection details); it only renames the profile in it.
- New setting `IMMICH_DB_USER` (default `panopticon_ro`) for the read-only Immich role. The migration sets it to `life_ro` in `site.env`, so an existing role keeps working; rename the role later with `pipeline/scripts/immich-panopticon-ro.sql` if you want.
- `ci/smoke.sh` boots the API in CI and checks that strangers are refused; the duplicate `api/llm.py` is gone (the deploy installs `importers/llm.py` for both).
- Sources: "last update" for sources read from the analytics store (mail, bank, photos) is shown in your time zone, not as UTC, and "today" follows your calendar day. The pipeline panel names the failed steps instead of a blank "Last failure".

### Fixed
- `panopticon-deploy` enables Caddy as well as restarting it, so a host that had the stock unit disabled keeps serving after a reboot.
- Migration 0001 now copies the mail relay host from the old mbsyncrc into `site.env` as `MAIL_RELAY_HOST` (the renamed mail script needs it set).
- Sources: the Instagram (Dropbox) row counts every file ever taken, not only those still in Dropbox. Once an export is imported the Dropbox copy is deleted, which used to make the row read "no data, never".
- Sources page: the ? icon stays whole when a source name is long.

### Security
- API refusals (401, 403) now carry the same security headers as every other answer.

## 0.9.0 - 2026-12-10

Release candidate for 1.0.0.

**Upgrade:** remove `LOCAL_TZ`, `HOME_TZ` and `TZ_NAME` from your env files (`DEFAULT_TZ` replaces them) and run `python deploy/settings.py check /etc/panopticon`; reload Caddy's config (the app now sends a report-only Content-Security-Policy); API links to `GET /api/auth/logout` no longer work, sign-out is a POST.

- Settings registry (`deploy/settings.py`); `.env.example` is generated from it. **Upgrade:** removed `LOCAL_TZ`,
  `HOME_TZ`, `TZ_NAME` (use `DEFAULT_TZ`), `JELLYFIN_TOKEN`, the extra TickTick names and `LLM_EMBED_SIZE`.
- CI workflows, route snapshot (`docs/api-routes.txt`), ingest contract test, `docs/API.md`, and the host layout (now the "On the host" section of `ARCHITECTURE.md`).
- `SECURITY.md`, `CONTRIBUTING.md`, issue and pull request templates.
- Security: the login throttle and the activity log use the address uvicorn derives from the trusted proxy, not the
  client-supplied `X-Forwarded-For`.
- Security: API answers carry `nosniff`, `Referrer-Policy` and `X-Frame-Options` by default; sign-out is now `POST /api/auth/logout` that answers `{"redirect": ...}` (a link can no longer sign you out; the web app handles this); export archives refuse a file over 512 MB unpacked or a compression ratio over 200 (`parsers.read_member`).
- Security: an upload can only be continued, read or cancelled by the user who started it, and half-sent uploads older than 7 days are removed when a new upload starts.
- `GET /api/version` (signed-in) returns the deployed version; the deploy installs `VERSION`.
- Sources page shows the deployed version. The portal sends a report-only Content-Security-Policy (see `deploy/Caddyfile`).
- Fix: accent colour swatch ring was clipped in Settings.

## 0.1.0 - 2026-12-10

First public release.

- Portal: API, importers, inbox router, web app, deploy units, dbt pipeline, Android and Windows companions.
- Sign-in modes `oidc`, `local`, `none` (`AUTH_MODE`); secret storage `env` or `infisical` (`SECRETS_BACKEND`).
- All site-specific values are environment variables; see `.env.example`.
- **Upgrade (from the private pre-release):** set `panopticon.tz` on the database, move site settings into
  `/etc/panopticon/site.env`, and set `LLM_ALLOWED_HOSTS` (model calls are refused without it).
