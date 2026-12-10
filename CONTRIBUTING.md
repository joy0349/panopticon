[← README](README.md)

# Contributing

Panopticon is built for one person's own data and is shared as-is. Issues and pull requests are welcome, but
there is no promise to merge anything that does not fit that purpose; for a larger change, open an issue first.

Read [AGENTS.md](AGENTS.md) first. Its hard rules apply to every change: no telemetry or third-party calls,
model calls only through the guarded client, default-deny routes, idempotent importers, nothing site-specific in
code, and no real data in tests.

## Before you open a pull request

```bash
pip install -r api/requirements.txt -r tests/requirements.txt ruff
ruff check .
python ci/check_no_skips.py        # all tests; a skipped test fails
bash ci/run_collector_tests.sh
cd web && npm ci && npx tsc -b && npm run build
```

The workflows in `.github/workflows` also run these, using the same scripts that are in `ci/`:

| Check | What it covers |
|---|---|
| shellcheck | every bash script, found by its shebang |
| PSScriptAnalyzer | the PowerShell scripts (errors only) |
| Schema test | `sql/schema.sql` applied twice on PostgreSQL 17; the `ask` view columns compared with `sql/ask-surface.txt` |
| `dbt parse` | the analytics project, no database needed |
| Secret scan | gitleaks |
| API smoke test | boots the API and checks that strangers are refused |

## Conventions that trip people up

- **New file?** `git add` it before running the tests: the settings test reads tracked files.
- **Route added or removed?** Regenerate `docs/api-routes.txt` with `python tests/test_api_surface.py --write`
  and review the diff.
- **New or changed setting?** Declare it in `deploy/settings.py`; `.env.example` is generated from it.
- **Changed a view in the `ask` schema?** Refresh `sql/ask-surface.txt` (`ci/schema_test.sh`, see its header).
- **User-visible change?** Add a line to `CHANGELOG.md` under Unreleased, with an **Upgrade** line if operators
  must act.

> [!NOTE]
> Use synthetic test data only (`alice`, `example.test`, coordinates 40.0 / -75.0). Never commit secrets, exports
> or personal data. Report vulnerabilities privately, as described in [SECURITY.md](SECURITY.md).
