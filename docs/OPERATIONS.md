[← README](../README.md)

# Operating Panopticon

What to expect from the host, and how to back up, restore, upgrade and troubleshoot. Paths and units are listed
in [ARCHITECTURE.md](../ARCHITECTURE.md#on-the-host).

**Contents:** [Requirements](#requirements) · [Backup](#backup) · [Restore](#restore) · [Upgrade](#upgrade) ·
[Troubleshooting](#troubleshooting)

## Requirements

| | Measured on the author's host | Notes |
|---|---|---|
| **OS** | Debian 13 | Ubuntu 24.04 or newer should work but is untested |
| **CPU / RAM** | 6 cores, 16 GB; about 2 GB in use | The language model runs elsewhere. A host with no photos, documents or model should manage on far less; 2 cores and 4 GB is a reasonable starting point (an estimate, not measured) |
| **System disk** | 7 GB used | Code, Python, Node, PostgreSQL binaries |
| **Database** | 3.3 GB | Grows with messages, mail, location and photo metadata |
| **Data disk** | 22 GB raw uploads (`/srv/personal-data`), 34 GB derived data (`/srv/local`) | Both scale with what you import; derived data is rebuildable |

Optional, and only needed for the feature beside each: **Immich** (photos, face search), **Paperless-ngx**
(documents), a **local model server** (Ask, digests, document and receipt reading). Without them everything else
still runs.

> [!IMPORTANT]
> Put `/srv/personal-data` on encrypted storage. It holds your raw exports. Jobs refuse to run while the
> `.panopticon-mounted` marker is missing, so a disk that fails to mount is never written to by mistake.

## Backup

Back up three things:

1. **The database.** A logical dump is portable between machines:

   ```bash
   sudo -u postgres pg_dump -Fc -f /path/to/backups/panopticon-$(date -u +%Y%m%d).dump panopticon
   ```

2. **`/srv/personal-data/`.** Your raw exports and uploads. Everything else can be rebuilt from these, so this is
   the part that cannot be replaced. Use whatever you already trust (snapshots, `rsync`, restic).
3. **`/etc/panopticon/`.** The settings and the secrets folder, including OAuth state in
   `/var/lib/panopticon-spotify/` and `/var/lib/panopticon-drive/` if you use those sources. Treat the copy as
   secret.

Not worth backing up: `/srv/local/` (the DuckDB marts, the built web app and scratch space are all rebuilt by the
nightly job and by `panopticon-deploy`).

> [!NOTE]
> The author's own `panopticon-backup` script (in `pipeline/scripts/`) is written for one site: it also dumps a
> second database and a Timelinize file, and writes to a fixed path. Read it before using it; the commands above
> are the portable version.

## Restore

On a new host:

1. Install as in the [Quick start](../README.md#quick-start) (`deploy/panopticon-bootstrap`). This creates the
   users, the database and the schema.
2. Stop the API so nothing writes during the restore:

   ```bash
   systemctl stop panopticon-api
   ```

3. Restore the dump over the fresh schema:

   ```bash
   sudo -u postgres pg_restore --clean --if-exists --no-owner -d panopticon /path/to/panopticon.dump
   ```

4. Put back `/srv/personal-data/` and `/etc/panopticon/`, then run `deploy/panopticon-deploy` from the
   repository checkout. It re-applies the schema (harmless on restored data) and restarts the services.

The schema step matters: it creates the `collector`, `portal` and `panopticon_ask` roles and their grants, which a
dump does not carry across hosts. This sequence has been tested; afterwards the Ask role can still read its views.

## Upgrade

1. Read the **Upgrade** lines in [CHANGELOG.md](../CHANGELOG.md) for every release between yours and the new one.
2. Back up the database (above).
3. Copy the new checkout to `/opt/panopticon/src` and run, as root:

   ```bash
   deploy/panopticon-deploy
   ```

Most upgrades need nothing else: `sql/schema.sql` only adds, and is applied again on every deploy. A release that
cannot be additive ships a migration in `deploy/migrations/` (dry run first, then `--apply`; each documents its
own rollback) and says so in its Upgrade line. Upgrading from 0.9.0 to the current schema was tested on a real
PostgreSQL: existing rows stay, new tables appear, and the Ask views match the published list.

`GET /api/version` returns the deployed release.

## Troubleshooting

**First, look at the Sources page.** It shows when each source last succeeded, and the reason when one is
waiting (for example a missing token). Most "nothing is arriving" cases are answered there.

| Symptom | Check |
|---|---|
| Site will not load | `systemctl status panopticon-api caddy`; then `journalctl -u panopticon-api -n 50` |
| Always sent to sign-in, or locked out | `AUTH_MODE` in `/etc/panopticon/panopticon.env`. For the local login page, `panopticon-user list` and `panopticon-user passwd NAME` |
| A source shows stale | `systemctl list-timers 'panopticon-*'`, then `journalctl -u panopticon-<name> -n 50` (polled sources are `panopticon-pull@<name>`) |
| A source says it is waiting | Its token is missing. Add it to `/etc/panopticon/secrets.d/<name>.env` (or the Infisical folder) and run the timer's service once |
| An uploaded export was not imported | Look in `/srv/personal-data/bronze/inbox/failed/`, and `journalctl -u panopticon-router`. A file kept by the router with `needs_parser` means no importer exists for it yet |
| A job exits at once saying storage is not mounted | `/srv/personal-data/.panopticon-mounted` is missing: mount the encrypted volume (or `touch` the marker on a deliberate first setup) |
| Ask answers "model unavailable" | `LLM_*` settings and `LLM_ALLOWED_HOSTS` in `/etc/panopticon/llm.env`; the host must be on the allow list |
| A setting seems ignored | `python deploy/settings.py check /etc/panopticon` reports unknown or malformed values |
| After a deploy something is broken | Re-run `deploy/panopticon-deploy` (safe to repeat), then `journalctl -p warning -n 50` |

If a unit failed, `systemctl --failed` lists it. Reports of bugs are welcome as issues; never paste your own data
or tokens into one.
