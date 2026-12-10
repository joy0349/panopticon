import datetime as dt
import json
import pathlib
import random
import sys
import tempfile
import unittest
import zipfile

root = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "importers"), str(root / "api")]

import analyze  # noqa: E402
import insights  # noqa: E402

UTC = dt.timezone.utc
TODAY = dt.date(2026, 6, 15)  # a Monday


def at(day, hour, minute=0):
    return dt.datetime(2026, 6, day, hour, minute, tzinfo=UTC)


def days(values, end=TODAY):
    return {end - dt.timedelta(days=len(values) - i): float(v) for i, v in enumerate(values)}


class Places(unittest.TestCase):
    def test_a_stay_and_a_drive(self):
        track = [(at(1, 8, m), 40.0, -75.0, 10) for m in (0, 5, 20)]
        track += [(at(1, 8, 25 + m), 40.0 + m / 100, -75.0, 10) for m in range(1, 5)]  # moving
        found = analyze.stay_points(track)
        self.assertEqual([(v["start"], v["end"]) for v in found], [(at(1, 8), at(1, 8, 20))])

    def test_one_stray_fix_does_not_split_a_stay(self):
        track = [(at(1, 8), 40.0, -75.0, 10), (at(1, 8, 10), 40.0, -75.0, 10), (at(1, 8, 11), 40.01, -75.0, 10),
                 (at(1, 8, 12), 40.0, -75.0, 10), (at(1, 9), 40.0, -75.0, 10)]
        self.assertEqual(len(analyze.stay_points(track)), 1)

    def test_long_silence_and_bad_fixes(self):
        track = [(at(1, 8), 40.0, -75.0, 10), (at(2, 8), 40.0, -75.0, 10)]
        self.assertEqual(analyze.stay_points(track), [])
        track = [(at(1, 8), 40.0, -75.0, 900), (at(1, 9), 40.0, -75.0, 900)]
        self.assertEqual(analyze.stay_points(track), [])

    def test_the_denser_recorder_wins(self):
        a = [{"start": at(1, 8), "end": at(1, 12), "points": 50}]
        b = [{"start": at(1, 9), "end": at(1, 11), "points": 3}, {"start": at(1, 13), "end": at(1, 14), "points": 3}]
        self.assertEqual([v["points"] for v in analyze.without_overlaps([b, a])], [50, 3])

    def test_home_work_and_own_names(self):
        visits = []
        for d in (1, 2, 3, 4):  # Monday to Thursday, June 2026
            visits.append({"start": at(d, 0), "end": at(d, 8), "lat": 40.0, "lon": -75.0})
            visits.append({"start": at(d, 9), "end": at(d, 17), "lat": 40.1, "lon": -75.0})
        visits.append({"start": at(5, 18), "end": at(5, 19), "lat": 40.2, "lon": -75.0})
        analyze.places(visits, UTC)
        self.assertEqual([visits[0]["label"], visits[1]["label"], visits[-1]["label"]], ["Home (guess)", "Work (guess)", None])
        analyze.places(visits, UTC, [(40.2001, -75.0, "Gym")])
        self.assertEqual(visits[-1]["label"], "Gym")


class SleepScore(unittest.TestCase):
    def test_the_longest_sleep_of_the_day_gives_the_score(self):
        rows = [("d1", at(1, 0), at(1, 7), 80.0), ("d1", at(1, 14), at(1, 15), 40.0),
                ("d2", at(2, 0), at(2, 8), None), ("d2", at(2, 1), at(2, 7), 70.0),
                ("d3", at(3, 0), at(3, 8), None), ("d3", at(3, 14), at(3, 15), 40.0)]
        self.assertEqual(analyze.sleep_scores(rows), {"d1": 80.0, "d2": 70.0})


class SleepStages(unittest.TestCase):
    def test_overlapping_records_count_once_and_naps_add_up(self):
        def rec(day, a, b, stage):
            return (day, a, b, {"sessions": [{"stages": [[a.timestamp(), b.timestamp(), stage]]}]})
        rows = [rec("d1", at(1, 0), at(1, 7), "deep"), rec("d1", at(1, 1), at(1, 6), "deep"),
                rec("d1", at(1, 14), at(1, 15), "rem"), ("d2", at(2, 0), at(2, 7), {})]
        got = analyze.sleep_stages(rows)
        self.assertEqual((got["deep"], got["rem"]), ({"d1": 420.0}, {"d1": 60.0}))


class Reels(unittest.TestCase):
    def test_different_reels_a_day(self):
        day = dt.date(2026, 6, 2)
        rows = [(day, "a"), (day, "a"), (day, "b"), (day, None)]
        self.assertEqual(analyze.reels_per_day(rows, [(at(1, 9), at(3, 9))], UTC), {day: 2})

    def test_only_whole_days_count_and_a_quiet_one_is_zero(self):
        rows = [(dt.date(2026, 6, d), f"r{d}") for d in (1, 2, 4, 5)]
        got = analyze.reels_per_day(rows, [(at(1, 9), at(5, 9))], UTC)
        self.assertEqual({d.day: n for d, n in got.items()}, {2: 1, 3: 0, 4: 1})

    def test_exports_that_do_not_overlap_leave_the_seam_empty(self):
        spans = [(at(1, 9), at(5, 16)), (at(6, 14), at(9, 9))]
        got = analyze.reels_per_day([], spans, UTC)
        self.assertEqual(sorted(d.day for d in got), [2, 3, 4, 7, 8])
        overlapping = [(at(1, 9), at(5, 16)), (at(4, 14), at(9, 9))]
        self.assertEqual(sorted(d.day for d in analyze.reels_per_day([], overlapping, UTC)), list(range(2, 9)))

    def test_a_short_seam_between_daily_exports_is_covered(self):
        spans = [(at(1, 17), at(2, 16)), (at(2, 17), at(3, 17)), (at(3, 18), at(4, 17))]
        got = analyze.reels_per_day([], spans, UTC)
        self.assertEqual(sorted(d.day for d in got), [2, 3])
        apart = [(at(1, 17), at(2, 16)), (at(2, 19), at(3, 17))]
        self.assertEqual(analyze.reels_per_day([], apart, UTC), {})

    def test_days_are_local(self):
        zone = dt.timezone(dt.timedelta(hours=-5))
        got = analyze.reels_per_day([], [(at(1, 4), at(3, 4))], zone)  # 11 PM to 11 PM there
        self.assertEqual(list(got), [dt.date(2026, 6, 1)])

    def test_coverage_is_read_from_the_exports(self):
        stamps = [int(at(1, 9).timestamp()), int(at(4, 9).timestamp())]
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d, "x.zip")
            with zipfile.ZipFile(path, "w") as zf:
                zf.writestr("your_instagram_activity/story_interactions/stories_viewed.json",
                            json.dumps([{"timestamp": t} for t in reversed(stamps)]))
            self.assertEqual(analyze.watch_log_spans([path, pathlib.Path(d, "gone.zip")]), [(at(1, 9), at(4, 9))])

    def test_can_be_asked_about(self):
        import ask

        import re

        self.assertIn("reels_scrolled", ask.TOTALS)
        # the metrics the model is told about (the comment on ask.daily) must all exist
        schema = pathlib.Path(__file__).resolve().parents[1].joinpath("sql", "schema.sql").read_text(encoding="utf-8")
        told = re.search(r"comment on view ask\.daily is '[^']*?Metrics: (.*?)\. Sum totals", schema).group(1).split()
        self.assertIn("reels_scrolled", told)
        self.assertEqual(set(told) - set(analyze.METRICS), set())
        self.assertEqual(set(ask.TOTALS) - set(told), set())


class Series(unittest.TestCase):
    def test_union_hours(self):
        self.assertEqual(analyze.union_hours([(at(1, 1), at(1, 5)), (at(1, 4), at(1, 6)), (at(1, 8), at(1, 9))]), 6)

    def test_counts_are_zero_between_records_and_today_is_left_out(self):
        rows = {dt.date(2026, 6, 10): 3, dt.date(2026, 6, 12): 1, TODAY: 9, dt.date(1899, 12, 31): 1}
        self.assertEqual(len(analyze.filled("photos", rows, TODAY)), 3)
        self.assertEqual(len(analyze.filled("steps", rows, TODAY)), 2)
        # known to be quiet up to a later day: zeros run on, but never into today
        longer = analyze.filled("photos", rows, TODAY, TODAY + dt.timedelta(days=3))
        self.assertEqual((max(longer), longer[max(longer)]), (TODAY - dt.timedelta(days=1), 0.0))
        # records after the day they are complete to are kept, with no zeros made up around them
        early = analyze.filled("photos", rows, TODAY, dt.date(2026, 6, 10))
        self.assertEqual(sorted(early), [dt.date(2026, 6, 10), dt.date(2026, 6, 12)])
        items = [{"metric": "spend"}, {"metric": "steps"}]
        self.assertEqual(analyze.settled(items, dt.date(2026, 6, 12), {"spend": dt.date(2026, 6, 10)}), items[1:])

    def test_unusual_day(self):
        values = [8000] * 99 + [25000]
        found = analyze.anomalies({"steps": days(values)}, TODAY)
        self.assertEqual(len(found), 1)
        self.assertIn("Unusually high steps", found[0]["title"])
        self.assertEqual(analyze.anomalies({"steps": days([8000] * 100)}, TODAY), [])

    def test_a_real_link_is_found_and_noise_is_not(self):
        rnd = random.Random(1)
        base = [rnd.gauss(0, 1) for _ in range(300)]
        series = {"sleep_h": days([7 + b for b in base]), "steps": days([8000 + 900 * b + rnd.gauss(0, 500) for b in base]),
                  "photos": days([rnd.gauss(10, 3) for _ in base])}
        self.assertEqual([i["key"] for i in analyze.correlations(series, TODAY)], ["link:sleep_h:steps:up"])

    def test_a_shared_trend_is_not_a_link(self):
        rnd = random.Random(2)
        series = {"sleep_h": days([i / 20 + rnd.gauss(0, 1) for i in range(300)]),
                  "photos": days([i / 2 + rnd.gauss(0, 5) for i in range(300)])}
        self.assertEqual(analyze.correlations(series, TODAY), [])

    def test_week_summary(self):
        monday, items = analyze.week_summary({"photos": days([1] * 28 + [3] * 7), "sleep_h": days([7] * 35)}, TODAY)
        self.assertEqual(monday, dt.date(2026, 6, 8))
        got = {i["metric"]: (i["value"], i["usual"]) for i in items}
        self.assertEqual(got, {"photos": (21, 7), "sleep_h": (7, 7)})

    def test_a_source_that_ends_mid_week_is_left_out(self):
        _, items = analyze.week_summary({"photos": days([1] * 30, TODAY - dt.timedelta(days=3))}, TODAY)
        self.assertEqual(items, [])

    def test_stale(self):
        now = at(15, 12)
        found = analyze.stale([("texts", at(5, 12), 3), ("calls", at(15, 1), 7), ("mail", None, 2)], now)
        self.assertEqual([i["title"] for i in found], ["No new texts for 10 days"])


class Names(unittest.TestCase):
    def test_place_name(self):
        self.assertEqual(insights.place_name({"place": "1,2", "name": "  The   gym "}), ("1,2", "The gym"))
        self.assertEqual(insights.place_name({"lat": 40, "lon": -74.5, "name": "Gym"}), ((40.0, -74.5), "Gym"))
        for bad in (None, {}, {"place": "", "name": "x"}, {"place": "1", "name": "x" * 61}, {"name": "x"},
                    {"lat": 91, "lon": 0, "name": "x"}, {"lat": "40", "lon": 0, "name": "x"}):
            with self.assertRaises(ValueError):
                insights.place_name(bad)


class Recent(unittest.TestCase):
    def test_days_in_order_today_from_the_raw_count_and_gaps_left_empty(self):
        yesterday = TODAY - dt.timedelta(days=1)
        got = analyze.recent({"photos": {yesterday: 4.0}}, {"photos": {TODAY: 2, yesterday: 4}}, TODAY)
        self.assertEqual((len(got["days"]), got["days"][-1]), (8, TODAY.isoformat()))
        self.assertEqual(got["rows"][0]["values"], [None] * 6 + [4.0, 2.0])


if __name__ == "__main__":
    unittest.main()
