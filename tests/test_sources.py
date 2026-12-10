import datetime as dt
import pathlib
import sys
import types
import unittest

root = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "api")]
sys.modules.setdefault("fastapi", types.SimpleNamespace(FastAPI=object, HTTPException=Exception, Request=object))
import sources  # noqa: E402

NOW = dt.datetime(2026, 12, 6, 12, tzinfo=dt.timezone.utc)


class Conn:
    """Answers each query by a word it contains; a missing word raises, like a missing table."""
    def __init__(self, answers):
        self.answers = answers
        self.rolled = 0

    def execute(self, sql):
        for key, val in self.answers.items():
            if key in sql:
                if isinstance(val, Exception):
                    raise val
                return types.SimpleNamespace(fetchone=lambda v=val: v, fetchall=lambda v=val: v)
        raise RuntimeError("no such table")

    def rollback(self):
        self.rolled += 1


class Collect(unittest.TestCase):
    def rows(self, pg, duck=None):
        return {r["id"]: r for r in sources.collect(pg, duck, NOW)}

    def test_has_data_and_age(self):
        r = self.rows(Conn({"location_points": (5, NOW - dt.timedelta(days=3))}))["location"]
        self.assertEqual((r["state"], r["records"], r["ago_days"], r["automatic"]), ("ok", 5, 3, True))

    def test_empty_source(self):
        r = self.rows(Conn({"screen_events": (0, None)}))["screen"]
        self.assertEqual((r["state"], r["last"], r["ago_days"]), ("empty", None, None))

    def test_one_unreadable_source_does_not_hide_the_rest(self):
        pg = Conn({"phone_events": (2, NOW), "screen_events": RuntimeError("boom")})
        rows = self.rows(pg)
        self.assertEqual(rows["phone"]["state"], "ok")
        self.assertEqual(rows["screen"]["state"], "unknown")
        self.assertIn("could not be read", rows["screen"]["note"])
        self.assertGreater(pg.rolled, 0)

    def test_databases_that_are_down_show_unknown(self):
        rows = sources.collect(None, None, NOW)
        self.assertEqual({r["state"] for r in rows}, {"unknown"})

    def test_failing_sync_shows_failing_but_keeps_last_good(self):
        good = NOW - dt.timedelta(days=2)
        pg = Conn({"sync_state": [("ticktick", False, NOW, good, "token expired")], "from tasks": (9, NOW)})
        r = self.rows(pg)["tasks"]
        self.assertEqual((r["state"], r["note"], r["ago_days"]), ("failing", "token expired", 2))

    def test_naive_duckdb_timestamps(self):
        duck = Conn({"silver_emails": (7, dt.datetime(2026, 12, 5, 12))})
        self.assertEqual(self.rows(None, duck)["mail"]["ago_days"], 1)


class Manual(unittest.TestCase):
    def test_manual_rows(self):
        old = NOW - dt.timedelta(days=400)
        rows = {r["id"]: r for r in sources.manual({"spotify": NOW - dt.timedelta(days=5), "discord": old},
                                                    {"spotify": 2, "discord": 1}, NOW)}
        self.assertFalse(rows["spotify"]["automatic"])
        self.assertEqual(rows["spotify"]["state"], "ok")
        self.assertEqual(rows["discord"]["state"], "due")
        self.assertEqual(rows["telegram"]["state"], "empty")
        self.assertIsNone(rows["telegram"]["last"])

    def test_linkedin_is_listed_and_due_after_six_months(self):
        def row(last, files):
            return {r["id"]: r for r in sources.manual({"linkedin": last} if last else {}, {"linkedin": files}, NOW)}["linkedin"]
        fresh = row(NOW - dt.timedelta(days=100), 1)
        self.assertEqual((fresh["name"], fresh["state"], fresh["automatic"]), ("LinkedIn", "ok", False))
        self.assertEqual(row(NOW - dt.timedelta(days=200), 1)["state"], "due")
        self.assertEqual(row(None, 0)["state"], "empty")

    def test_hinge_is_listed_and_due_after_a_year(self):
        def row(last, files):
            return {r["id"]: r for r in sources.manual({"hinge": last} if last else {}, {"hinge": files}, NOW)}["hinge"]
        self.assertEqual((row(NOW - dt.timedelta(days=100), 1)["name"], row(NOW - dt.timedelta(days=100), 1)["state"]), ("Hinge", "ok"))
        self.assertEqual(row(NOW - dt.timedelta(days=400), 1)["state"], "due")
        self.assertEqual(row(None, 0)["state"], "empty")

    def test_outlook_files_are_listed(self):
        row = {r["id"]: r for r in sources.manual({}, {}, NOW)}["outlook-pst"]
        self.assertEqual((row["name"], row["state"], row["automatic"]), ("Outlook mail (.pst)", "empty", False))


if __name__ == "__main__":
    unittest.main()


class Zones(unittest.TestCase):
    def test_a_zoneless_timestamp_is_taken_as_utc(self):
        import datetime as dt
        naive = dt.datetime(2026, 12, 10, 14, 30, 11)
        self.assertEqual(sources._utc(naive).isoformat(), "2026-12-10T14:30:11+00:00")
        aware = dt.datetime(2026, 12, 10, 9, 30, tzinfo=dt.timezone(dt.timedelta(hours=-5)))
        self.assertIs(sources._utc(aware), aware)
        self.assertIsNone(sources._utc(None))
