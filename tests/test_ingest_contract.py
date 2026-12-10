"""The device ingest contract: payloads shaped like the ones the clients really send must parse.

Fixtures mirror clients/android (Events.kt, ActivityWatch.kt, SamsungHealth.kt), clients/windows/panopticon-aw-sync.ps1
and OwnTracks HTTP mode. If a client changes its payload, this file and docs/API.md change with it.
"""
import datetime as dt
import pathlib
import sys
import unittest

root = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "api"), str(root / "importers")]

import activitywatch  # noqa: E402
import parsers  # noqa: E402
import phone  # noqa: E402


class Phone(unittest.TestCase):
    def test_every_kind_parses(self):
        events = [{"kind": k, "ts": "2026-12-05T12:00:00.000Z", "app": "App", "package": "com.example", "title": "t", "text": "x"}
                  for k in phone.KINDS]
        self.assertEqual([e["kind"] for e in phone.parse({"events": events})], list(phone.KINDS))

    def test_data_use_carries_byte_counts_and_is_updated_in_place(self):
        e = {"kind": "data_use", "ts": "2026-12-05T00:00:00Z", "package": "com.example", "data": {"wifi": 10, "mobile": 2}}
        a = phone.parse({"events": [e]})[0]
        b = phone.parse({"events": [{**e, "data": {"wifi": 99, "mobile": 5}}]})[0]
        self.assertEqual(a["dedupe"], b["dedupe"])  # same day and app: the row is updated, not duplicated

    def test_limits_and_bad_input(self):
        ok = {"kind": "screen", "ts": "2026-12-05T12:00:00Z"}
        self.assertEqual(len(phone.parse({"events": [ok] * phone.MAX_EVENTS})), phone.MAX_EVENTS)
        for bad in ({"events": [ok] * (phone.MAX_EVENTS + 1)}, {"events": [{"kind": "nope", "ts": "2026-12-05T12:00:00Z"}]},
                    {"events": [{"kind": "screen", "ts": "2026-12-05T12:00:00"}]}, {"events": [{"kind": "screen"}]}, [], {}):
            with self.assertRaises(ValueError):
                phone.parse(bad)


class Activity(unittest.TestCase):
    def test_every_kind_parses(self):
        # Windows script and Android both send start as an ISO time with a zone, duration in seconds
        events = [{"kind": k, "bucket": f"aw-{k}", "start": "2026-12-05T12:00:00+00:00", "duration": 30.5, "app": "a", "title": "t"}
                  for k in activitywatch.KINDS]
        out = activitywatch.parse({"events": events})
        self.assertEqual({e["kind"] for e in out}, set(activitywatch.KINDS))
        self.assertEqual(next(e for e in out if e["kind"] == "unlock")["duration"], 0.0)

    def test_zero_length_is_dropped_and_limits_hold(self):
        e = {"kind": "window", "start": "2026-12-05T12:00:00Z", "duration": 0}
        self.assertEqual(activitywatch.parse({"events": [e]}), [])
        with self.assertRaises(ValueError):
            activitywatch.parse({"events": [{**e, "duration": 1}] * (activitywatch.MAX_EVENTS + 1)})
        with self.assertRaises(ValueError):
            activitywatch.parse({"events": [{**e, "duration": 1, "start": "2026-12-05T12:00:00"}]})

    def test_overlong_events_are_dropped(self):
        e = {"kind": "window", "start": "2026-12-05T12:00:00Z", "duration": activitywatch.LONGEST + 1}
        self.assertEqual(activitywatch.parse({"events": [e]}), [])


class Health(unittest.TestCase):
    def test_batch_shape(self):
        payload = {
            "samples": [{"type": "sleep", "uid": "abc-1", "start": "2026-12-05T01:00:00Z", "end": "2026-12-05T08:00:00Z",
                         "value": None, "unit": None, "device": "watch", "data": {"score": 80, "sessions": []}}],
            "deleted": [{"type": "sleep", "uid": "abc-0"}],
            "daily": [{"date": "2026-12-05", "metric": "steps", "value": 8123}],
        }
        samples, deleted, daily = parsers.health_batch(payload)
        self.assertEqual((len(samples), len(deleted), len(daily)), (1, 1, 1))
        self.assertEqual(daily[0]["date"], dt.date(2026, 12, 5))

    def test_empty_batch_and_rejections(self):
        self.assertEqual(parsers.health_batch({}), ([], [], []))
        for bad in ([], {"samples": "x"}, {"samples": [{"type": "Bad Type", "uid": "u", "start": "2026-12-05T01:00:00Z"}]},
                    {"samples": [{"type": "sleep", "start": "2026-12-05T01:00:00Z"}]},
                    {"daily": [{"date": "2026-12-05", "metric": "steps", "value": True}]},
                    {"samples": [{"type": "x", "uid": "u", "start": "2026-12-05T01:00:00Z"}] * (parsers.MAX_BATCH + 1)}):
            with self.assertRaises(ValueError):
                parsers.health_batch(bad)


class OwnTracks(unittest.TestCase):
    MSG = {"_type": "location", "lat": 40.0, "lon": -75.0, "tst": 1796400000, "acc": 12, "alt": 30, "vel": 36, "batt": 77, "tid": "ab"}

    def test_location(self):
        row = parsers.owntracks(self.MSG)
        self.assertEqual((row["lat"], row["lon"], row["battery_pct"], row["speed_mps"]), (40.0, -75.0, 77, 10.0))
        self.assertEqual(row["ts"].tzinfo, dt.timezone.utc)

    def test_other_messages_and_bad_positions_are_ignored(self):
        self.assertIsNone(parsers.owntracks({"_type": "lwt", "tst": 1}))
        self.assertIsNone(parsers.owntracks({**self.MSG, "lat": 123.0}))
        self.assertIsNone(parsers.owntracks({**self.MSG, "lat": "40"}))


if __name__ == "__main__":
    unittest.main()
