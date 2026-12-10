import datetime as dt
import pathlib
import sys
import unittest

sys.path[:0] = [str(pathlib.Path(__file__).resolve().parents[1] / "api")]

import activitywatch as aw

T = dt.datetime(2026, 12, 1, 9, tzinfo=dt.timezone.utc)


def ev(kind, minute, minutes, app, device="pc"):
    return {"device": device, "kind": kind, "start": T + dt.timedelta(minutes=minute), "duration": minutes * 60, "app": app}


class Screen(unittest.TestCase):
    def test_a_window_counts_only_while_someone_is_there(self):
        got = aw.summary([ev("window", 0, 60, "editor"), ev("afk", 0, 20, "not-afk"), ev("afk", 20, 30, "afk"),
                          ev("afk", 50, 30, "not-afk")])
        self.assertEqual((got["seconds"], got["apps"][0]["seconds"]), (1800, 1800))

    def test_two_devices_at_once_count_once(self):
        got = aw.summary([ev("window", 0, 30, "editor"), ev("phone", 10, 30, "chat", "phone")])
        self.assertEqual(got["seconds"], 2400)

    def test_the_home_screen_is_not_use(self):
        got = aw.summary([ev("phone", 0, 10, "One UI Home", "phone"), ev("phone", 30, 5, "chat", "phone")])
        self.assertEqual((got["seconds"], [a["app"] for a in got["apps"]]), (300, ["chat"]))

    def test_split_into_desktop_and_mobile(self):
        got = aw.summary([ev("window", 0, 30, "editor"), ev("afk", 0, 30, "not-afk"), ev("phone", 10, 40, "chat", "phone"),
                          ev("phone", 60, 10, "One UI Home", "phone")])
        self.assertEqual((got["desktop"]["seconds"], got["mobile"]["seconds"], got["seconds"]), (1800, 2400, 3000))
        self.assertEqual([a["app"] for a in got["desktop"]["apps"]], ["editor"])
        self.assertEqual([a["app"] for a in got["mobile"]["apps"]], ["chat"])
        self.assertEqual(len(got["mobile"]["blocks"]), 1)

    def test_unlocks_are_counted_and_have_no_length(self):
        sent = {"kind": "unlock", "start": "2026-12-01T09:00:00+00:00", "duration": 0}
        got = aw.parse({"events": [sent]})
        self.assertEqual([(e["kind"], e["duration"]) for e in got], [("unlock", 0.0)])
        day = aw.summary([ev("unlock", 0, 0, "", "phone"), ev("unlock", 5, 0, "", "phone"), ev("phone", 5, 1, "chat", "phone")])
        self.assertEqual((day["unlocks"], day["seconds"]), (2, 60))

    def test_parse(self):
        good = {"kind": "window", "start": "2026-12-01T09:00:00.5+00:00", "duration": 3, "app": "a"}
        self.assertEqual(len(aw.parse({"events": [good, {**good, "duration": 0}]})), 1)
        for bad in ({}, {"events": [{**good, "kind": "x"}]}, {"events": [{**good, "start": "2026-12-01T09:00:00"}]}):
            with self.assertRaises(ValueError):
                aw.parse(bad)


class Blocks(unittest.TestCase):
    def test_short_breaks_join_and_long_ones_split(self):
        at = lambda m: dt.datetime(2026, 1, 1, 9, tzinfo=dt.timezone.utc) + dt.timedelta(minutes=m)
        got = aw.blocks([("b", "pc", at(12), at(40)), ("a", "pc", at(0), at(10)), ("a", "pc", at(90), at(95))])
        self.assertEqual([(s["start"], s["end"], s["apps"]) for s in got], [(at(0), at(40), ["b", "a"]), (at(90), at(95), ["a"])])


if __name__ == "__main__":
    unittest.main()
