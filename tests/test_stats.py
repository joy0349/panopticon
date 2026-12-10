import datetime as dt
import pathlib
import random
import sys
import unittest

root = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "importers"), str(root / "api")]

import dailystats  # noqa: E402
import stats  # noqa: E402

END = dt.date(2026, 6, 14)


def run(values, end=END):
    return {end - dt.timedelta(days=len(values) - 1 - i): float(v) for i, v in enumerate(values)}


class Describe(unittest.TestCase):
    def test_figures(self):
        d = stats.describe(run([1, 2, 3, 4, 5]), True)
        self.assertEqual((d["n"], d["mean"], d["median"], d["min"], d["max"], d["p25"], d["p75"], d["total"]),
                         (5, 3, 3, 1, 5, 2, 4, 15))
        self.assertAlmostEqual(d["sd"], 1.5811, places=3)
        self.assertAlmostEqual(d["skew"], 0)
        self.assertIsNone(stats.describe(run([1, 2]), False)["total"])
        self.assertEqual(stats.describe({}, True), {"n": 0})

    def test_slope_per_30_days(self):
        self.assertAlmostEqual(stats.slope(run(range(40))), 30)
        self.assertIsNone(stats.slope(run(range(10))))

    def test_mann_whitney(self):
        p, delta = stats.mann_whitney(list(range(20, 40)), list(range(20)))
        self.assertEqual(delta, 1)
        self.assertLess(p, 0.001)
        p, delta = stats.mann_whitney([1] * 20, [1] * 20)
        self.assertEqual((p, delta), (1.0, 0))


class Spans(unittest.TestCase):
    def test_compared_with(self):
        start = dt.date(2026, 6, 1)
        self.assertEqual(stats.compared_span(start, END, "prev"), (dt.date(2026, 5, 18), dt.date(2026, 5, 31)))
        self.assertEqual(stats.compared_span(start, END, "year"), (dt.date(2025, 6, 1), dt.date(2025, 6, 14)))
        self.assertIsNone(stats.compared_span(None, END, "prev"))
        self.assertEqual(stats.year_earlier(dt.date(2028, 2, 29)), dt.date(2027, 2, 28))

    def test_summary_leaves_missing_days_out_and_needs_14_to_compare(self):
        series = {"steps": run([100] * 20 + [200] * 20), "sleep_h": run([7] * 5)}
        rows = {r["key"]: r for r in stats.summary(series, END - dt.timedelta(days=19), END,
                                                   (END - dt.timedelta(days=39), END - dt.timedelta(days=20)))}
        self.assertEqual((rows["steps"]["n"], rows["steps"]["mean"], rows["steps"]["versus"]["diff"]), (20, 200, 100))
        self.assertEqual(rows["sleep_h"]["n"], 5)
        self.assertIsNone(rows["sleep_h"]["versus"]["diff"])
        self.assertEqual(len(rows["steps"]["spark"]), 20)

    def test_order_keeps_families_together(self):
        self.assertEqual(stats.ordered(["texts_sent", "distance_km", "sleep_h", "steps", "nonsense"]),
                         ["steps", "distance_km", "sleep_h", "texts_sent"])


class Correlations(unittest.TestCase):
    def setUp(self):
        random.seed(1)
        a = [random.random() for _ in range(200)]
        self.series = {"steps": run(a), "sleep_h": run([0] + a[:-1]), "photos": run([random.random() for _ in range(200)]),
                       "spend": run([1] * 20)}

    def test_pairs_once_without_lag(self):
        got = stats.correlate(self.series, None, END, "raw", 0)
        self.assertEqual(len(got["cells"]), 3)
        self.assertEqual(got["left_out"], ["spending"])

    def test_lag_finds_the_next_day(self):
        got = stats.correlate(self.series, None, END, "raw", 1)
        self.assertEqual(len(got["cells"]), 6)
        best = got["strongest"][0]
        self.assertEqual((best["a"], best["b"], best["n"]), ("steps", "sleep_h", 199))
        self.assertGreater(best["r"], 0.99)
        points = stats.pair(self.series, "steps", "sleep_h", None, END, "raw", 1)
        self.assertEqual(len(points), 199)
        self.assertEqual(points[0][1], points[0][2])

    def test_bh(self):
        self.assertEqual(dailystats.bh_adjust([0.01, 0.04, 0.03]), [0.03, 0.04, 0.04])
        self.assertEqual(dailystats.bh_adjust([]), [])


class Unusual(unittest.TestCase):
    def test_a_day_odd_in_three_ways(self):
        series = {"steps": run([3000] * 60 + [20000]), "sleep_h": run([7] * 60 + [2]),
                  "photos": run([3] * 60 + [90]), "temp_high": run([60] * 60 + [110])}
        got = stats.unusual(series, END - dt.timedelta(days=6), END)
        self.assertEqual({f["key"] for f in got["days"]}, {"steps", "sleep_h", "photos"})
        self.assertEqual([s["day"] for s in got["several"]], [END.isoformat()])


if __name__ == "__main__":
    unittest.main()
