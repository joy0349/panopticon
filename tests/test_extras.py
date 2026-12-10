import datetime as dt
import pathlib
import sys
import unittest

root = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "api")]

try:
    import extras
except ImportError:  # FastAPI is not installed on the workstation
    import types
    sys.modules["fastapi"] = types.SimpleNamespace(FastAPI=object, HTTPException=Exception, Request=object)
    import extras
    del sys.modules["fastapi"]


class Log(unittest.TestCase):
    def test_what_is_logged(self):
        self.assertTrue(extras.loggable("GET", "/api/timeline/day"))
        self.assertTrue(extras.loggable("POST", "/api/uploads"))
        for method, path in (("GET", "/api/auth/verify"), ("POST", "/api/ingest/health"), ("GET", "/api/photos/x/thumb"),
                             ("PATCH", "/api/uploads/abc"), ("GET", "/api/ask/123"), ("GET", "/api/access")):
            self.assertFalse(extras.loggable(method, path), path)

    def test_a_refreshing_page_counts_once(self):
        extras._recent.clear()
        key = ("a", "/x", 200)
        self.assertEqual([extras.repeated(key, t) for t in (0, 10, 100)], [False, True, False])


class Rest(unittest.TestCase):
    def test_exports_due(self):
        now = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)
        got = {r["label"]: r for r in extras.due({"google-takeout": now - dt.timedelta(days=200), "spotify": now}, now)}
        self.assertEqual((got["Google Takeout"]["overdue"], got["Spotify"]["overdue"], got["Facebook"]["last"]), (True, False, None))


if __name__ == "__main__":
    unittest.main()
