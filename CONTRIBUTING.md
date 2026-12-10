# Contributing

Panopticon is built for one person's own data and is shared as-is. Issues and pull requests are welcome, but
there is no promise to merge anything that does not fit that purpose; for a larger change, open an issue first.

Read [AGENTS.md](AGENTS.md) first. Its hard rules apply to every change: no telemetry or third-party calls,
model calls only through the guarded client, default-deny routes, idempotent importers, nothing site-specific in
code, and no real data in tests.

## Before you open a pull request

```
pip install -r api/requirements.txt -r tests/requirements.txt ruff
ruff check .
python ci/check_no_skips.py        # all tests; a skipped test fails
bash ci/run_collector_tests.sh
cd web && npm ci && npx tsc -b && npm run build
```

CI also runs shellcheck, PSScriptAnalyzer, a schema test on PostgreSQL 17 (applied twice), `dbt parse` and a
secret scan. Adding or removing an API route changes `docs/api-routes.txt`; regenerate it with
`python tests/test_api_surface.py --write` and review the diff. Settings live in `deploy/settings.py`;
`.env.example` is generated from it.

Use synthetic test data only (`alice`, `example.test`, coordinates 40.0 / -75.0). Never commit secrets, exports or
personal data. Report vulnerabilities privately, as described in [SECURITY.md](SECURITY.md).
