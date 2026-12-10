#!/usr/bin/env python3
"""The user's own GitHub activity. Read only.

One token (GITHUB_TOKEN) names one account: everything is read as `viewer`, never another user or an organisation's
member list. The only POST is GraphQL, and every query is a fixed text in this file (no mutation exists here), so the
client can read and do nothing else. What is kept, per event: the time, the kind, the repository name and the title of
a pull request, issue or conversation. Bodies, diffs, commit messages and other people's names are never requested.

  commit        commits in one repository on one day (count)          pr_opened, pr_merged   pull requests you opened
  issue_opened  issues you opened                                      review                 pull request reviews you gave
  comment       issue and pull request comments you wrote             star                   repositories you starred
  repo_created  repositories you own, at creation
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.request

import parsers
import pull

URL = os.environ.get("GITHUB_API_URL", "https://api.github.com/graphql")
WINDOW = dt.timedelta(days=90)   # a commit entry is one per repository per day: 90 days stay under one page of 100
OVERLAP = dt.timedelta(days=30)  # re-read, so a pull request merged or an issue changed later is picked up
PAGE = 100
MAX_PAGES = 200

VIEWER = "query { viewer { login createdAt } }"
COMMITS = """query($from: DateTime!, $to: DateTime!) { viewer { contributionsCollection(from: $from, to: $to) {
  commitContributionsByRepository(maxRepositories: 100) { repository { nameWithOwner }
    contributions(first: 100) { nodes { occurredAt commitCount } } } } } }"""
CONTRIBUTIONS = """query($from: DateTime!, $to: DateTime!, $after: String) { viewer { contributionsCollection(from: $from, to: $to) {
  %s(first: 100, after: $after) { pageInfo { hasNextPage endCursor } nodes { %s } } } } }"""
PULLS = ("pullRequestContributions", "pullRequest { number title createdAt mergedAt repository { nameWithOwner } }")
ISSUES = ("issueContributions", "issue { number title createdAt repository { nameWithOwner } }")
REVIEWS = ("pullRequestReviewContributions", "occurredAt pullRequest { number title repository { nameWithOwner } }")
COMMENTS = """query($after: String) { viewer { issueComments(first: 100, after: $after, orderBy: {field: UPDATED_AT, direction: DESC}) {
  pageInfo { hasNextPage endCursor } nodes { createdAt updatedAt issue { number title } repository { nameWithOwner } } } } }"""
STARS = """query($after: String) { viewer { starredRepositories(first: 100, after: $after, orderBy: {field: STARRED_AT, direction: DESC}) {
  pageInfo { hasNextPage endCursor } edges { starredAt node { nameWithOwner } } } } }"""
REPOS = """query($after: String) { viewer { repositories(first: 100, after: $after, ownerAffiliations: OWNER,
  orderBy: {field: CREATED_AT, direction: DESC}) { pageInfo { hasNextPage endCursor } nodes { createdAt nameWithOwner } } } }"""


def when(value) -> dt.datetime | None:
    try:
        got = dt.datetime.fromisoformat((value or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return got if got.tzinfo else got.replace(tzinfo=dt.timezone.utc)


def text(value, limit: int = 500) -> str:
    return "".join(c for c in str(value or "") if c >= " " or c in "\t")[:limit]


def client(token: str):
    """query(text, **variables) -> the `data` object. POST of a fixed query; no redirects (the token is never forwarded)."""
    opener = urllib.request.build_opener(pull._NoRedirect)

    def query(body: str, **variables):
        data = json.dumps({"query": body, "variables": variables}).encode()
        request = urllib.request.Request(URL, data=data, method="POST", headers={
            "Authorization": f"Bearer {token}", "Content-Type": "application/json", "User-Agent": "panopticon"})
        for attempt in range(4):
            try:
                with opener.open(request, timeout=60) as r:
                    got = json.loads(r.read() or b"null")
            except urllib.error.HTTPError as exc:
                if exc.code in (429, 500, 502, 503) and attempt < 3:
                    time.sleep(10 * (attempt + 1))
                    continue
                if exc.code in (401, 403):
                    raise pull.Refused(f"GitHub refused the token ({exc.code})") from None
                raise pull.Refused(f"GitHub answered {exc.code}") from None
            except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError):
                if attempt == 3:
                    raise pull.Refused("GitHub could not be read") from None
                time.sleep(5 * (attempt + 1))
                continue
            if not isinstance(got, dict) or not isinstance(got.get("data"), dict):
                # the messages are GitHub's own and can name a repository: keep only that it failed
                raise pull.Refused("GitHub gave an unexpected answer" if not (got or {}).get("errors") else "GitHub reported an error")
            return got["data"]
        raise pull.Refused("GitHub could not be read")

    return query


def pages(query, body: str, path: tuple[str, ...], stop=None, **variables):
    """Every node of a connection, newest first when `stop(node)` says an older one is not needed."""
    after = None
    for _ in range(MAX_PAGES):
        node = query(body, after=after, **variables)
        for key in path:
            node = (node or {}).get(key) or {}
        for item in node.get("nodes") if "nodes" in node else node.get("edges") or []:
            if stop and stop(item):
                return
            yield item
        info = node.get("pageInfo") or {}
        if not info.get("hasNextPage") or not info.get("endCursor"):
            return
        after = info["endCursor"]


def event(kind: str, ts, repo, title, key: tuple, count: int = 1) -> dict | None:
    if not ts or not repo:
        return None
    return {"ts": ts, "kind": kind, "repo": text(repo, 200), "title": text(title) or None, "count": count,
            "dedupe": parsers.dedupe_key("github", kind, repo, *key)}


def windows(start: dt.datetime, end: dt.datetime):
    while start < end:
        yield start, min(start + WINDOW, end)
        start += WINDOW


def collect(query, since: dt.datetime | None, now: dt.datetime) -> tuple[str, list[dict]]:
    me = query(VIEWER)["viewer"]
    login, joined = text(me.get("login"), 100), when(me.get("createdAt")) or now - dt.timedelta(days=365)
    start = max(joined, since) if since else joined
    out: list[dict | None] = []
    for a, b in windows(start, now):
        span = {"from": a.isoformat(), "to": b.isoformat()}
        for entry in (query(COMMITS, **span)["viewer"]["contributionsCollection"]["commitContributionsByRepository"] or []):
            repo = (entry.get("repository") or {}).get("nameWithOwner")
            for c in (entry.get("contributions") or {}).get("nodes") or []:
                out.append(event("commit", when(c.get("occurredAt")), repo, None, (c.get("occurredAt"),), int(c.get("commitCount") or 1)))
        for field, nodes in (PULLS, ISSUES, REVIEWS):
            body = CONTRIBUTIONS % (field, nodes)
            for n in pages(query, body, ("viewer", "contributionsCollection", field), **span):
                if "pullRequest" in n and "occurredAt" in n:  # a review
                    p = n["pullRequest"] or {}
                    out.append(event("review", when(n.get("occurredAt")), (p.get("repository") or {}).get("nameWithOwner"),
                                     p.get("title"), (p.get("number"), n.get("occurredAt"))))
                elif "pullRequest" in n:
                    p = n["pullRequest"] or {}
                    repo = (p.get("repository") or {}).get("nameWithOwner")
                    out.append(event("pr_opened", when(p.get("createdAt")), repo, p.get("title"), (p.get("number"),)))
                    out.append(event("pr_merged", when(p.get("mergedAt")), repo, p.get("title"), (p.get("number"),)))
                else:
                    i = n.get("issue") or {}
                    out.append(event("issue_opened", when(i.get("createdAt")), (i.get("repository") or {}).get("nameWithOwner"),
                                     i.get("title"), (i.get("number"),)))

    def older(item, field):
        ts = when(item.get(field))
        return bool(since and ts and ts < since)

    for n in pages(query, COMMENTS, ("viewer", "issueComments"), stop=lambda e: older(e, "updatedAt")):  # newest update first
        i = n.get("issue") or {}
        out.append(event("comment", when(n.get("createdAt")), (n.get("repository") or {}).get("nameWithOwner"),
                         i.get("title"), (i.get("number"), n.get("createdAt"))))
    for n in pages(query, STARS, ("viewer", "starredRepositories"), stop=lambda e: older(e, "starredAt")):
        out.append(event("star", when(n.get("starredAt")), (n.get("node") or {}).get("nameWithOwner"), None, (n.get("starredAt"),)))
    for n in pages(query, REPOS, ("viewer", "repositories"), stop=lambda e: older(e, "createdAt")):
        out.append(event("repo_created", when(n.get("createdAt")), n.get("nameWithOwner"), None, ()))
    seen, rows = set(), []
    for r in out:  # the same pull request is listed in every window it touches
        if r and r["dedupe"] not in seen:
            seen.add(r["dedupe"])
            rows.append(r)
    return login, rows


UPSERT = (
    "insert into github_events (ts, kind, repo, title, count, account, dedupe) values "
    "(%(ts)s, %(kind)s, %(repo)s, %(title)s, %(count)s, %(account)s, %(dedupe)s) "
    "on conflict (account, dedupe) do update set title = excluded.title, count = excluded.count, ts = excluded.ts")


def store(conn, login: str, rows: list[dict]) -> int:
    with conn.transaction():
        with conn.cursor() as cur:
            cur.executemany(UPSERT, [{**r, "account": login} for r in rows])
    return len(rows)


def main() -> int:
    import psycopg

    with psycopg.connect(pull.PG_DSN, autocommit=True) as conn:
        token = pull.secret("GITHUB_TOKEN")
        if not token:
            pull.note(conn, "github", False, "waiting for GITHUB_TOKEN in the secrets store (folder /github)")
            print("no token yet")
            return 0
        got = conn.execute("select good from sync_state where name = 'github'").fetchone()
        try:
            now = dt.datetime.now(dt.timezone.utc)
            login, rows = collect(client(token), got[0] - OVERLAP if got and got[0] else None, now)
            count = store(conn, login, rows)
        except pull.Refused as exc:
            pull.note(conn, "github", False, str(exc))
            print(exc)
            return 1
        pull.note(conn, "github", True, f"{count} events read for {login}")
    print(json.dumps({"events": count}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
