import datetime as dt
import pathlib
import sys
import unittest

root = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "api")]

import healthview  # noqa: E402

UTC = dt.timezone.utc
D = dt.date


class Trends(unittest.TestCase):
    def test_gaps_stay_and_earlier_period_compares(self):
        days = {D(2026, 6, 1): 10, D(2026, 6, 3): 30, D(2026, 5, 31): 8, D(2026, 7, 1): 99}
        got = healthview.summarise(days, D(2026, 6, 1), D(2026, 6, 3), "day")
        self.assertEqual([p["value"] for p in got["points"]], [10, None, 30])
        self.assertEqual((got["average"], got["before"], got["latest"]["value"]), (20, 8, 30))

    def test_months(self):
        got = healthview.summarise({D(2025, 12, 5): 2, D(2025, 12, 25): 4, D(2026, 2, 1): 6}, None, D(2026, 2, 10), "month")
        self.assertEqual([(p["date"], p["value"]) for p in got["points"]],
                         [("2025-12-01", 3), ("2026-01-01", None), ("2026-02-01", 6)])
        self.assertIsNone(got["before"])

    def test_nothing_in_range_says_when_it_was_last_seen(self):
        got = healthview.summarise({D(2020, 1, 1): 1}, D(2026, 1, 1), D(2026, 2, 1), "day")
        self.assertEqual((got["points"], got["last_seen"]), ([], "2020-01-01"))


class Records(unittest.TestCase):
    def sleep(self, h, hours, stage="deep"):
        a = dt.datetime(2026, 6, 10, h, tzinfo=UTC)
        b = a + dt.timedelta(hours=hours)
        return {"start_ts": a, "end_ts": b,
                "data": {"sessions": [{"stages": [[int(a.timestamp()), int(b.timestamp()), stage]]}]}}

    def test_overlapping_records_are_not_added_up_but_a_nap_is(self):
        got = healthview.nights([self.sleep(1, 7), self.sleep(2, 5, "light"), self.sleep(15, 1, "rem")], UTC)
        self.assertEqual(got[0]["stages"], {"deep": 420, "light": 0, "rem": 60, "awake": 0})
        self.assertEqual((got[0]["start"].hour, got[0]["end"].hour, got[0]["naps"]), (1, 8, 1))

    def test_workouts_from_both_sources(self):
        a = dt.datetime(2026, 6, 10, 12, tzinfo=UTC)
        row = {"start_ts": a, "end_ts": a + dt.timedelta(minutes=30)}
        samsung = healthview.workout({**row, "source": "samsung-health", "data": {
            "exercise": "walking", "sessions": [{"distance_m": 1500, "calories_kcal": 80, "mean_heart_rate": 101}]}})
        fit = healthview.workout({**row, "source": "google-fit", "data": {"sport": "BIKING", "distance_m": 5000, "calories": 120}})
        self.assertEqual((samsung["km"], samsung["kcal"], samsung["bpm"]), (1.5, 80, 101))
        self.assertEqual((fit["kind"], fit["km"], fit["kcal"], fit["bpm"], fit["minutes"]), ("biking", 5.0, 120, None, 30))


if __name__ == "__main__":
    unittest.main()
