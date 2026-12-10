# Changelog

Versions follow [SemVer](https://semver.org/). While the major version is 0, a minor bump (0.x.0) can need
action from you (a new required setting, a schema change, a renamed unit, a changed default); a patch bump is
fixes and docs. Every entry that needs action has an **Upgrade** line. The schema is idempotent:
`deploy/panopticon-deploy` re-applies `sql/schema.sql` on every deploy.

The Android app (`clients/android`) has its own `versionName`.

## 0.1.0 - 2026-12-10

First public release.

- Portal: API, importers, inbox router, web app, deploy units, dbt pipeline, Android and Windows companions.
- Sign-in modes `oidc`, `local`, `none` (`AUTH_MODE`); secret storage `env` or `infisical` (`SECRETS_BACKEND`).
- All site-specific values are environment variables; see `.env.example`.
- **Upgrade (from the private pre-release):** set `panopticon.tz` on the database, move site settings into
  `/etc/panopticon/site.env`, and set `LLM_ALLOWED_HOSTS` (model calls are refused without it).
