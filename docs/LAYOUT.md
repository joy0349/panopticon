[← README](../README.md)

# Filesystem layout, users and units

Where `panopticon-deploy` puts things on the host. These paths are fixed; they are part of what an upgrade may
rely on, so a change to one needs a migration (see [CHANGELOG.md](../CHANGELOG.md)).

## Users

| User | Runs | Notes |
|---|---|---|
| `portal` | `panopticon-api.service` | System user, home `/var/lib/panopticon`, no login shell |
| `collector` | The importer, puller and analysis timers | Owns the per-source state directories below; supplementary group `analytics` reads the gold tables |
| `analytics` | The nightly dbt and DuckDB pipeline | Owns `/srv/local/gold`, `/srv/local/silver` and the scratch and staging folders |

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
| `/srv/personal-data/` | The data: `bronze/` (raw uploads and archives, `bronze/inbox/{incoming,complete,failed}`), `phone/`. Should be encrypted storage. The file `/srv/personal-data/.panopticon-mounted` marks it as mounted: jobs refuse to run without it, so an unmounted disk is never written to the wrong place |
| `/srv/local/` | Rebuildable data: `gold/` (the DuckDB marts), `silver/`, `scratch/`, `staging/`, and the built web app under `portal/` |

> [!IMPORTANT]
> `/srv/personal-data/.panopticon-mounted` is a marker file, not data. Jobs refuse to run without it, so an
> unmounted encrypted disk is never written to the wrong place. Keep it on the encrypted volume.

## Units

`panopticon-api.service` listens on `127.0.0.1:8090` behind Caddy, which terminates TLS. The rest are
`panopticon-<job>.service` plus a `.timer` (or `.path` for the router): analyze, digest, docread, drive, faces,
maildocs, maildocs-send, meaning, net-* (tailscale, authentik, gateway), nightly, paperless-backup, phone,
receipts, router, spotify, ticktick, visits, weather, and the templated `pull@` (jellyfin, openwebui, github, ...).
List them with:

```bash
systemctl list-timers 'panopticon-*'
```

## Settings

Every environment variable is declared in `deploy/settings.py`; `.env.example` is generated from it, and the
check below validates the env files in a directory (default `/etc/panopticon`).

```bash
python deploy/settings.py check /etc/panopticon
```

## Fresh host

`deploy/panopticon-bootstrap` creates everything above on a clean Debian 13 host (the tested one; Ubuntu 24.04+ should work but is untested) (users `collector`, `analytics`, `portal`; `/srv/personal-data` with the `.panopticon-mounted` sentinel; `/srv/local`; the env files) and then runs `panopticon-deploy --install`. It is safe to run again: existing env files are kept.
