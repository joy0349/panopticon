# Filesystem layout, users and units

Where `panopticon-deploy` puts things on the host. These paths are fixed; they are part of what an upgrade may
rely on, so a change to one needs a migration (see CHANGELOG.md).

## Users

| User | Runs | Notes |
|---|---|---|
| `portal` | `panopticon-api.service` | System user, home `/var/lib/panopticon`, no login shell |
| `collector` | The importer, puller and analysis timers | Owns the per-source state directories below |

Database roles (created by `sql/schema.sql`): `panopticon_ask` is read-only and sees only the curated `ask` views.

## Paths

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

## Units

`panopticon-api.service` listens on `127.0.0.1:8090` behind Caddy, which terminates TLS. The rest are
`panopticon-<job>.service` plus a `.timer` (or `.path` for the router): analyze, digest, docread, drive, faces,
maildocs, meaning, phone, receipts, router, spotify, ticktick, visits, weather, and the templated `pull@`.
List them with `systemctl list-timers 'panopticon-*'`.

## Settings

Every environment variable is declared in `deploy/settings.py`; `.env.example` is generated from it, and
`python deploy/settings.py check [dir]` validates the env files in a directory (default `/etc/panopticon`).

## Fresh host

`deploy/panopticon-bootstrap` creates everything above on a clean Debian 13 / Ubuntu 24.04+ host (users `collector`, `analytics`, `portal`; `/srv/personal-data` with the `.panopticon-mounted` sentinel; `/srv/local`; the env files) and then runs `panopticon-deploy --install`. It is safe to run again: existing env files are kept.
