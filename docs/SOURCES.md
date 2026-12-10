[← README](../README.md)

# Sources: how each arrives, what is stored, what Ask can see

Every source Panopticon reads, in one place. **Ask** is the language model that answers questions; it can read
only the views in the `ask` schema (`sql/schema.sql`), so the last column is the privacy line for each source.
Add a row here whenever you add a source ([AGENTS.md](../AGENTS.md), section 6).

Every source here is either **automatic** (a timer or device pushes it) or an **occasional export** you drop in. None needs daily input from you; that is deliberate (see [ARCHITECTURE.md](../ARCHITECTURE.md#design-principle-hands-off)).

How a secret is stored depends on `SECRETS_BACKEND`: a file `/etc/panopticon/secrets.d/<folder>.env` (`env`) or a
folder `/<folder>` in Infisical. A job receives only its own folder. Every setting is declared in
`deploy/settings.py`; `.env.example` is generated from it.

> [!NOTE]
> **Ask column:** ✅ the model can read it through the named `ask` view · ❌ it cannot · ◐ only part of it, or
> through a read-only tool instead of a view.

## Exports you upload

Upload on the Data page or drop the file in the inbox; the router picks the importer from what is inside the
archive. The Sources page shows when each is due for a fresh export.

| Source | Kind | Stored in | What is left out | Ask |
|---|---|---|---|---|
| Google Takeout | `google-takeout` | `activity`, `messages`, `calendar_events`, `contacts`, `emails`, location | products without a parser (kept in the archive) | ✅ yes: `ask.web`, `ask.messages`, `ask.calendar`, `ask.emails`, `ask.people`, `ask.visits` |
| Google Maps Timeline | `google-timeline` | `location_points`, visits | | ◐ visits only (`ask.visits`, `ask.trips`) |
| Instagram, Facebook | `meta-instagram`, `meta-facebook` | `messages`, `activity`, `connections` | media files | ✅ yes: `ask.messages`, `ask.web`, `ask.people` |
| Samsung Health | `samsung-health` | `health_samples`, daily values | | ✅ yes: `ask.health`, `ask.daily` |
| Spotify | `spotify` | `activity` (source `spotify`) | | ✅ yes: `ask.web`, `ask.daily` |
| Discord | `discord` | `messages` (channel `discord`), `discord_channels` | billing, IP addresses, e-mail, phone, settings, telemetry | ✅ yes: `ask.messages`, `ask.people` |
| LinkedIn | `linkedin` | `messages`, `connections` | positions, education, posts, ads, logins | ✅ yes: `ask.messages`, `ask.people` |
| Telegram | `telegram` | nothing yet: the router recognises it but there is no importer, so the file waits (`needs_parser`) and stays in bronze | everything | ❌ no |
| Amazon orders | `amazon` | `purchases` | | ❌ no `ask` view |
| Contacts (vCard) | `contacts` | `contacts` | | ✅ yes: through `ask.people` |
| Outlook mail (.pst) | `outlook-pst` | `emails` | attachments | ✅ yes: `ask.emails` |
| **Hinge** | `hinge` | `hinge_events` (time and kind only) | message text, comments, names, match ids, photos, profile history, logs | ❌ **no**: no `ask` view, `hinge_*` filtered out of `ask.daily`, not in People, insights or digests |

Hinge records one row per like, pass, block, rose, message sent or received, and one per new conversation (the
first message of each match). The export has no matches or "met" file, so there is no match rate; Analytics shows
a 90-day like rate and new conversations per like instead.

## Read by a timer (live)

| Source | Secret (folder: names) | Stored in | Ask |
|---|---|---|---|
| **GitHub** (your own activity) | `github`: `GITHUB_TOKEN` | `github_events`: commits per repository per day, pull requests, issues, reviews, comments, stars, repositories created; titles and repository names, **including private repositories** | ✅ **yes**: `ask.github`, `ask.daily` |
| Immich (photos) | `immich`: `IMMICH_DB_PASSWORD`, `IMMICH_API_KEY` | read through a read-only database role; metadata and faces; the nightly pipeline builds `silver_photos` | ◐ no `ask` view; Ask's DuckDB tool reads `silver_photos` (city, country, date) |
| Paperless-ngx (documents) | its own login, in `panopticon.env` | `doc_fields`, receipts | ✅ yes: `ask.doc_fields`, `ask.receipts` |
| Jellyfin | `jellyfin`: `JELLYFIN_API_KEY`, `JELLYFIN_USER_ID` | `watched` | ✅ yes: `ask.watched` |
| Open WebUI | `openwebui`: `OPENWEBUI_API_KEY` | `ai_chats`, `ai_messages` (your own chats only) | ✅ yes: `ask.ai_messages` |
| TickTick | `ticktick`: `TICKTICK_API_TOKEN` | `tasks` | ✅ yes: `ask.tasks` |
| Spotify (live) | OAuth state in `/var/lib/panopticon-spotify` | `activity` | ✅ yes: `ask.web` |
| Bank (SimpleFIN) | `simplefin`: `SIMPLEFIN_ACCESS_URL` | DuckDB gold tables | ◐ no `ask` view; Ask's DuckDB tool (read-only, outside access off) reads `silver_transactions` and the spending summaries |
| Mail (Proton Bridge) | `protonmail`: `MAIL_BRIDGE_USER`, `MAIL_BRIDGE_PASSWORD` | DuckDB gold tables | ◐ no `ask` view; Ask's DuckDB tool reads `silver_emails` summaries (`ask.emails` is the mail imported from archives) |
| Dropbox (Instagram exports) | OAuth state in `/var/lib/panopticon-drive` | the export files, then the Instagram importer | ◐ as Instagram |
| Tailscale, Authentik, router | `tailscale`: `TAILSCALE_API_KEY`; `authentik`: `AUTHENTIK_EVENTS_TOKEN`; `gateway`: `GATEWAY_SSH_KEY` | `net_presence`, `auth_events` | ❌ no view |
| Weather (Open-Meteo) | none | `weather_days`; the only lookup that sends a position (rounded to about 10 km) | ✅ yes: `ask.weather` |

## Sent by your devices

Per-device tokens (the Devices page); the contract is in [API.md](API.md).

| Source | Stored in | Ask |
|---|---|---|
| OwnTracks location | `location_points` | ◐ derived visits and trips only (`ask.visits`, `ask.trips`) |
| Panopticon Link: Samsung Health | `health_samples` | ✅ yes: `ask.health` |
| Panopticon Link: phone monitor (notifications, power, screen, ...) | `phone_events` (codes, sign-in links and password-app text removed) | ✅ yes: `ask.notifications` |
| ActivityWatch, screen time | `screen_events` | ✅ yes: `ask.screen` |
| Texts and calls (a Syncthing sweep of the phone's backup files) | `messages`, `calls` | ✅ yes: `ask.messages`, `ask.calls` |

## Rules for a new source

1. Decide first whether the model may read it. If not, follow the "sensitive source" item in the importer recipe.
2. Store the least that answers your questions: counts or times before text, titles before bodies.
3. One secret folder per source, the narrowest scope that works.
4. Add the row here in the same change.
