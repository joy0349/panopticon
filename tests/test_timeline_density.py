import datetime as dt
import pathlib
import sys
import unittest

root = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "api"), str(root / "importers")]

import density  # noqa: E402

ZONE = dt.timezone(dt.timedelta(hours=-5))
DAY = dt.date(2026, 12, 1)


def at(hour, minute=0, day=1):
    return dt.datetime(2026, 12, day, hour, minute, tzinfo=ZONE)


class Steps(unittest.TestCase):
    def test_hourly_up_to_a_month_then_three_hourly(self):
        self.assertEqual([density.step_hours(n) for n in (1, 31, 32, 92)], [1, 1, 3, 3])

    def test_too_long_or_empty_is_refused(self):
        for days in (0, 93):
            with self.assertRaises(ValueError):
                density.step_hours(days)


class Grids(unittest.TestCase):
    def test_a_stay_counts_the_minutes_of_every_hour_it_covers(self):
        g = density.Grid(DAY, DAY, ZONE, 1)
        g.span("place", at(9, 45), at(11, 15))
        self.assertEqual(g.result()["place"], [["2026-12-01T09:00:00-05:00", 15.0], ["2026-12-01T10:00:00-05:00", 60.0],
                                               ["2026-12-01T11:00:00-05:00", 15.0]])

    def test_what_lies_outside_the_range_is_trimmed(self):
        g = density.Grid(DAY, DAY, ZONE, 1)
        g.span("sleep", at(23, 30, day=30) - dt.timedelta(days=30), at(0, 30))
        g.moment("message", at(0, 0, day=2))
        self.assertEqual(g.result(), {"sleep": [["2026-12-01T00:00:00-05:00", 30.0]]})

    def test_moments_are_counted_on_the_wall_clock_in_three_hour_buckets(self):
        g = density.Grid(DAY, DAY, ZONE, 3)
        for t in (at(12), at(14, 59), at(15)):
            g.moment("web", t)
        # analytics times have no zone and are UTC: 17:30 is 12:30 here
        g.moment("web", dt.datetime(2026, 12, 1, 17, 30))
        self.assertEqual(g.result()["web"], [["2026-12-01T12:00:00-05:00", 3], ["2026-12-01T15:00:00-05:00", 1]])


if __name__ == "__main__":
    unittest.main()
