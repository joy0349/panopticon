## What and why

## Checks
- [ ] `ruff check .` and `python ci/check_no_skips.py` pass
- [ ] Web changes: `npx tsc -b` and `npm run build` pass
- [ ] Route, setting or ingest-payload changes: `docs/api-routes.txt`, `deploy/settings.py`/`.env.example` and `docs/API.md` updated
- [ ] Synthetic test data only; no secrets or personal data
