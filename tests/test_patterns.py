import datetime as dt
import pathlib
import sys
import unittest

sys.path[:0] = [str(pathlib.Path(__file__).resolve().parents[1] / "importers")]

import patterns  # noqa: E402

UTC = dt.timezone.utc


def at(day, hour, minute=0):
    return dt.datetime(2026, 3, day, hour, minute, tzinfo=UTC)


class DayShape(unittest.TestCase):
    def test_after_midnight_belongs_to_the_evening_before(self):
        stamps = [at(2, 8), at(2, 12), at(2, 13), at(2, 23), at(3, 1, 30)] + [at(3, 9 + i) for i in range(5)]
        got = patterns.add_quiet(patterns.day_shape(stamps, UTC))
        first = got[dt.date(2026, 3, 2)]
        self.assertEqual((first["first"], first["last"], first["late"]), (8, 25.5, 1))
        self.assertEqual(first["quiet"], 7.5)
        self.assertIsNone(got[dt.date(2026, 3, 3)]["quiet"])

    def test_a_thin_day_says_nothing(self):
        self.assertEqual(patterns.day_shape([at(2, 8), at(2, 9)], UTC), {})


class Sleep(unittest.TestCase):
    def test_two_devices_and_a_short_wake_make_one_night(self):
        got = patterns.nights([(at(2, 23), at(3, 3)), (at(2, 23, 10), at(3, 2)), (at(3, 3, 30), at(3, 7)),
                               (at(3, 14), at(3, 15))], UTC)
        night = got[dt.date(2026, 3, 3)]
        self.assertEqual((night["bed"], night["wake"], night["hours"]), (23, 7, 7.5))

    def test_figures_compare_with_the_year_before_and_gaps_stay_empty(self):
        rows = [(at(d, 0), at(d, 8)) for d in range(1, 11)] + [(at(12, 2), at(12, 8))]
        found = patterns.add_spread(patterns.nights(rows, UTC))
        figures = patterns.sleep_figures(found)
        self.assertEqual((figures["now"]["hours"], figures["week"]["usual_hours"]), (8, 8))
        self.assertEqual(figures["week"]["short"], 2)
        self.assertIsNone(patterns.daily(found, ("hours",), 3)[1]["hours"])

    def test_a_thin_month_is_left_empty(self):
        days = {dt.date(2026, m, d): {"first": 8} for m, count in ((1, 2), (2, 6), (3, 1), (4, 5)) for d in range(1, count + 1)}
        got = patterns.monthly(days, ("first",))
        self.assertEqual([(r["date"][5:7], r["first"]) for r in got], [("02", 8), ("03", None), ("04", 8)])

    def test_nothing_recorded(self):
        self.assertIsNone(patterns.sleep_figures({}))
        self.assertEqual(patterns.monthly({}, ("bed",)), [])


class Interests(unittest.TestCase):
    def test_terms(self):
        self.assertEqual(patterns.terms("search", "Searched for the best film camera"), {"film", "camera", "film camera"})
        self.assertEqual(patterns.terms("search", "Visited https://example.com"), set())
        self.assertEqual(patterns.terms("youtube", "Watched https://youtu.be/x"), set())

    def test_new_rising_and_faded(self):
        end = dt.date(2026, 6, 30)
        items = []
        for i in range(450):
            day = end - dt.timedelta(days=i)
            items.append((day, "search", "Searched for weather"))
            if i < 10:
                items.append((day, "search", "Searched for film camera"))
            if i < 20 or 100 <= i < 105:
                items.append((day, "youtube", "Watched sourdough"))
            if 120 <= i < 200:
                items.append((day, "youtube", "Watched chess"))
        got = patterns.interests(items)
        self.assertEqual([r["term"] for r in got["new"]], ["film camera"])
        self.assertEqual([r["term"] for r in got["rising"]], ["sourdough"])
        self.assertEqual([r["term"] for r in got["faded"]], ["chess"])
        self.assertIsNone(patterns.interests([]))


if __name__ == "__main__":
    unittest.main()
