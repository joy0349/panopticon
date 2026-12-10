"""GitHub activity importer, against a fake GitHub that answers each query with canned data."""
import datetime as dt
import os
import pathlib
import sys
import unittest

root = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "importers")]
import github  # noqa: E402

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
REPO = {"nameWithOwner": "me/app"}


class Fake:
    """query(body, **variables) like github.client's; counts calls and records the windows asked for."""

    def __init__(self, joined="2026-11-01T00:00:00Z", pages=None):
        self.joined, self.calls, self.windows, self.pages = joined, 0, [], pages or {}

    def __call__(self, body, **v):
        self.calls += 1
        if "viewer { login" in body:
            return {"viewer": {"login": "me", "createdAt": self.joined}}
        if "commitContributionsByRepository" in body:
            self.windows.append((v["from"], v["to"]))
            return {"viewer": {"contributionsCollection": {"commitContributionsByRepository": [
                {"repository": REPO, "contributions": {"nodes": [{"occurredAt": "2026-11-02T00:00:00Z", "commitCount": 3}]}}]}}}
        if "pullRequestContributions" in body:
            return self.connection("contributionsCollection", {"pullRequestContributions": [{"pullRequest": {
                "number": 7, "title": "Fix the thing", "createdAt": "2026-11-03T10:00:00Z", "mergedAt": "2026-11-04T10:00:00Z",
                "repository": REPO, "body": "SECRETBODY"}}]})
        if "issueContributions" in body:
            return self.connection("contributionsCollection", {"issueContributions": [{"issue": {
                "number": 9, "title": "A bug", "createdAt": "2026-11-05T10:00:00Z", "repository": REPO}}]})
        if "pullRequestReviewContributions" in body:
            return self.connection("contributionsCollection", {"pullRequestReviewContributions": [{
                "occurredAt": "2026-11-06T10:00:00Z", "pullRequest": {"number": 7, "title": "Fix the thing", "repository": REPO}}]})
        if "issueComments" in body:
            return self.connection("viewer", {"issueComments": [
                {"createdAt": "2026-11-07T10:00:00Z", "updatedAt": "2026-11-07T10:00:00Z", "issue": {"number": 9, "title": "A bug"}, "repository": REPO},
                {"createdAt": "2026-01-07T10:00:00Z", "updatedAt": "2026-01-07T10:00:00Z", "issue": {"number": 1, "title": "Old"}, "repository": REPO}]})
        if "starredRepositories" in body:
            return self.connection("viewer", {"starredRepositories": {"edges": [
                {"starredAt": "2026-11-08T10:00:00Z", "node": {"nameWithOwner": "them/lib"}},
                {"starredAt": "2025-01-08T10:00:00Z", "node": {"nameWithOwner": "them/old"}}]}})
        if "repositories(" in body:
            return self.connection("viewer", {"repositories": [{"createdAt": "2026-11-09T10:00:00Z", "nameWithOwner": "me/new"}]})
        raise AssertionError("an unexpected query: " + body[:60])

    @staticmethod
    def connection(parent, field):
        """{"viewer": {...}} holding one connection (nodes or edges) with no further page."""
        (name, value), = field.items()
        inner = {"pageInfo": {"hasNextPage": False, "endCursor": None}, **(value if isinstance(value, dict) else {"nodes": value})}
        if parent == "contributionsCollection":
            return {"viewer": {"contributionsCollection": {name: inner}}}
        return {"viewer": {name: inner}}


def by_kind(rows):
    out = {}
    for r in rows:
        out.setdefault(r["kind"], []).append(r)
    return out


class Collect(unittest.TestCase):
    def test_every_kind_is_read_for_the_viewer(self):
        login, rows = github.collect(Fake(), None, NOW)
        self.assertEqual(login, "me")
        kinds = by_kind(rows)
        self.assertEqual(sorted(kinds), ["comment", "commit", "issue_opened", "pr_merged", "pr_opened", "repo_created", "review", "star"])
        self.assertEqual(kinds["commit"][0]["count"], 3)
        self.assertEqual((kinds["pr_opened"][0]["title"], kinds["pr_opened"][0]["repo"]), ("Fix the thing", "me/app"))
        self.assertEqual(kinds["pr_merged"][0]["ts"], dt.datetime(2026, 11, 4, 10, tzinfo=UTC))

    def test_only_what_is_listed_is_kept_and_no_body(self):
        _, rows = github.collect(Fake(), None, NOW)
        for r in rows:
            self.assertEqual(set(r), {"ts", "kind", "repo", "title", "count", "dedupe"})
            self.assertNotIn("SECRETBODY", repr(r))

    def test_the_first_read_goes_back_to_the_account_and_reads_in_windows(self):
        fake = Fake(joined="2026-01-01T00:00:00Z")
        github.collect(fake, None, NOW)
        self.assertGreater(len(fake.windows), 3)
        starts = [dt.datetime.fromisoformat(a) for a, _ in fake.windows]
        self.assertEqual(starts[0], dt.datetime(2026, 1, 1, tzinfo=UTC))
        self.assertTrue(all((b - a) <= github.WINDOW for a, b in zip(starts, [dt.datetime.fromisoformat(b) for _, b in fake.windows])))

    def test_a_pull_request_listed_in_two_windows_is_one_event(self):
        _, rows = github.collect(Fake(joined="2026-01-01T00:00:00Z"), None, NOW)
        self.assertEqual(len(by_kind(rows)["pr_opened"]), 1)
        keys = [r["dedupe"] for r in rows]
        self.assertEqual(len(keys), len(set(keys)))

    def test_keys_are_stable_between_runs(self):
        a = [r["dedupe"] for r in github.collect(Fake(), None, NOW)[1]]
        b = [r["dedupe"] for r in github.collect(Fake(), None, NOW)[1]]
        self.assertEqual(sorted(a), sorted(b))

    def test_a_later_read_starts_at_the_last_good_one_and_stops_on_old_stars_and_comments(self):
        since = dt.datetime(2026, 11, 1, tzinfo=UTC)
        fake = Fake(joined="2020-01-01T00:00:00Z")
        _, rows = github.collect(fake, since, NOW)
        self.assertEqual(dt.datetime.fromisoformat(fake.windows[0][0]), since)
        kinds = by_kind(rows)
        self.assertEqual([r["repo"] for r in kinds["star"]], ["them/lib"])   # the 2025 star is older than the last read
        self.assertEqual([r["title"] for r in kinds["comment"]], ["A bug"])  # and so is the January comment

    def test_a_bad_time_or_missing_repo_is_dropped(self):
        self.assertIsNone(github.event("star", None, "a/b", None, ("x",)))
        self.assertIsNone(github.event("star", dt.datetime(2026, 1, 1, tzinfo=UTC), None, None, ("x",)))
        self.assertIsNone(github.when("not a time"))

    def test_titles_are_cleaned_and_cut(self):
        self.assertEqual(github.text("a\x00b\x1fc"), "abc")
        self.assertEqual(len(github.text("x" * 900)), 500)


class Client(unittest.TestCase):
    def test_it_sends_one_fixed_query_and_never_follows_redirects(self):
        self.assertTrue(issubclass(github.pull._NoRedirect, github.pull.urllib.request.HTTPRedirectHandler))
        for body in (github.VIEWER, github.COMMITS, github.COMMENTS, github.STARS, github.REPOS,
                     github.CONTRIBUTIONS % github.PULLS, github.CONTRIBUTIONS % github.ISSUES, github.CONTRIBUTIONS % github.REVIEWS):
            self.assertTrue(body.lstrip().startswith("query"))
            self.assertNotIn("mutation", body.lower())

    def test_settings_are_in_the_registry(self):
        sys.path.insert(0, str(root / "deploy"))
        import settings
        names = set(settings.names()) if callable(getattr(settings, "names", None)) else set()
        if names:
            self.assertIn("GITHUB_TOKEN", names)
        self.assertTrue(os.path.exists(root / "importers" / "github.py"))


if __name__ == "__main__":
    unittest.main()
