"""Face search grouping, with made-up rows."""
import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "api"))
import faces  # noqa: E402


def row(person, asset, distance):
    return {"person": person, "asset": asset, "distance": distance, "day": dt.date(2026, 1, 2),
            "x1": 1, "y1": 2, "x2": 3, "y2": 4, "w": 10, "h": 20}


class Rank(unittest.TestCase):
    def test_groups_by_person_closest_first(self):
        rows = [row("b", "1", 0.3), row("a", "2", 0.55), row("b", "1", 0.6), row("b", "3", 0.7),
                row(None, "4", 0.71)]
        got = faces.rank(rows, {"b": "Test"})
        self.assertEqual([(p["name"], p["strength"], p["matches"]) for p in got],
                         [("Test", "strong", 2), (None, "possible", 1), (None, "weak", 0)])
        self.assertEqual([e["asset"] for e in got[0]["examples"]], ["1", "3"])  # one example per picture
        self.assertIsNone(got[2]["person"])

    def test_limits(self):
        rows = [row(str(i), str(i), 0.1 + i / 100) for i in range(20)]
        self.assertEqual(len(faces.rank(rows, {})), 8)
        self.assertEqual(faces.rank([], {}), [])


class Kinds(unittest.TestCase):
    def test_heif_by_content(self):
        self.assertTrue(faces.is_heif(bytes(4) + b"ftypheic" + bytes(4)))
        self.assertTrue(faces.is_heif(bytearray(4) + b"ftypmif1"))
        self.assertFalse(faces.is_heif(bytes(4) + b"ftypisom"))
        self.assertFalse(faces.is_heif(b"\xff\xd8\xff\xe0" + bytes(12)))
        self.assertFalse(faces.is_heif(b""))


class Social(unittest.TestCase):
    def test_one_per_picture_with_local_date(self):
        def r(i, member, distance):
            return {"id": i, "manifest_id": 1, "member": member, "distance": distance, "export": "meta-instagram",
                    "kind": "message", "thread": "t", "sender": "s", "title": None,
                    "taken": dt.datetime(2026, 1, 2, 3, 0, tzinfo=dt.timezone.utc)}
        got = faces.rank_social([r(1, "a", 0.2), r(2, "a", 0.3), r(3, "b", 0.7)], dt.timezone(dt.timedelta(hours=-5)))
        self.assertEqual([(p["id"], p["strength"], p["source"], p["date"]) for p in got],
                         [(1, "strong", "instagram", "2026-01-01"), (3, "weak", "instagram", "2026-01-01")])

    def test_square(self):
        self.assertEqual(faces.square([0.25, 0.25, 0.75, 0.75], 100, 100), (12, 12, 88, 88))


if __name__ == "__main__":
    unittest.main()
