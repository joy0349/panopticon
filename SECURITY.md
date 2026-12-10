# Security policy

Panopticon holds one person's most sensitive data, so security reports are welcome and taken seriously.

## Reporting a vulnerability

Please use GitHub's **private vulnerability reporting**: on the repository, open the **Security** tab and choose
**Report a vulnerability**. Do not open a public issue or pull request for a vulnerability, and do not include
real personal data in a report; a description or synthetic example is enough.

This is a one-person project run on a best-effort basis. Expect an acknowledgement within about a week and a fix
or a clear answer as soon as it can be done. There is no bug bounty.

## Supported versions

Only the latest release and `main` are supported. Fixes are not backported.

## Scope

In scope: the API and its authentication and sessions, device-token ingest, file upload and archive handling,
the language-model guard (`importers/llm.py`, which the deploy also installs next to the API), the read-only Ask role, and the deploy scripts.

Out of scope: a host that is already compromised, a misconfigured reverse proxy or exposed database, and
vulnerabilities in third-party software (report those upstream; Dependabot and CodeQL watch the dependencies).

## Running it safely

Keep it behind HTTPS on a network you control, set `LLM_ALLOWED_HOSTS`, and give each source token (GitHub,
TickTick, ...) the narrowest scope that works; one token per source, kept in the secrets backend. Read the
security notes in
[README.md](README.md) and the hard rules in [AGENTS.md](AGENTS.md) before exposing anything.
