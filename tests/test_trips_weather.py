import datetime as dt
import pathlib
import sys
import unittest

root = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "importers")]

import trips
import weather

D = dt.date(2026, 3, 1)
HOME, SECOND, FAR = (40.7, -74.0), (42.4, -76.5), (34.0, -118.2)


def day(n):
    return D + dt.timedelta(days=n)


class Trips(unittest.TestCase):
    def track(self):
        days = {day(n): [HOME] for n in range(20)}
        days.update({day(n): [SECOND] for n in range(20, 40)})
        return days

    def test_two_homes_are_not_trips(self):
        self.assertEqual(trips.find(self.track(), day(100)), [])

    def test_a_trip_survives_a_silent_day_but_not_a_return(self):
        days = self.track()
        days.update({day(41): [FAR], day(43): [FAR], day(44): [HOME], day(45): [FAR]})
        first, second = trips.find(days, day(100))
        self.assertEqual((first["start"], first["end"], first["seen"], second["start"]), (day(41), day(43), 2, day(45)))
        self.assertGreater(first["km"], 3000)
        self.assertEqual(trips.named(first, [(day(41), 34.05, -118.25, "Los Angeles"), (day(41), 40.7, -74.0, "Elsewhere")]), "Los Angeles")

    def test_too_little_track_says_nothing(self):
        self.assertEqual(trips.find({day(0): [HOME], day(1): [FAR]}, day(9)), [])


class Weather(unittest.TestCase):
    def test_only_coarse_positions_and_dates_go_out(self):
        here = weather.cells([(day(0), 40.71, -74.02, 5), (day(0), 34.0, -118.2, 1), (day(30), 40.7, -74.0, 1)])
        sent = weather.plan(here, day(31))
        self.assertEqual({(p["latitude"], p["longitude"]) for _, p, _ in sent}, {("40.7", "-74.0")})
        self.assertEqual(sorted(u for u, _, _ in sent), sorted([weather.ARCHIVE, weather.RECENT]))
        self.assertEqual(set(sent[0][1]), {"latitude", "longitude", "daily", "timezone", "temperature_unit",
                                           "precipitation_unit", "start_date", "end_date"})

    def test_only_asked_days_are_kept(self):
        answer = {"daily": {"time": ["2026-03-01", "2026-03-02"], "temperature_2m_max": [50.0, 60.0],
                            "temperature_2m_min": [40, 41], "sunshine_duration": [7200, None]}}
        [r] = weather.readings(answer, {day(0)})
        self.assertEqual((r["high"], r["sun"], r["rain"]), (50.0, 2.0, None))


if __name__ == "__main__":
    unittest.main()
