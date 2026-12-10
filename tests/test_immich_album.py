"""Album import wording and dates, made-up values."""
import datetime as dt
import os
import sys
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "importers"))
import immich_album  # noqa: E402


class Wording(unittest.TestCase):
    def test_description(self):
        base = {"kind": "message", "thread": "T", "sender": "S", "title": None, "taken": None}
        self.assertEqual(immich_album.description(base, "Instagram"), 'Instagram message in "T", sent by S')
        self.assertEqual(immich_album.description({**base, "kind": "posts", "title": "hi"}, "Instagram"),
                         "Instagram posts: hi")

    def test_date(self):
        item = zipfile.ZipInfo("a.jpg", (2020, 1, 2, 3, 4, 6))
        self.assertEqual(immich_album.taken({"taken": None}, item), "2020-01-02T03:04:06Z")
        when = dt.datetime(2021, 5, 6, 7, 8, 9, tzinfo=dt.timezone.utc)
        self.assertEqual(immich_album.taken({"taken": when}, item), "2021-05-06T07:08:09Z")


if __name__ == "__main__":
    unittest.main()
