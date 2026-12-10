import datetime as dt
import io
import json
import pathlib
import sys
import unittest

sys.path[:0] = [str(pathlib.Path(__file__).resolve().parents[1] / "importers")]

import spotify as s  # noqa: E402

AT = dt.datetime(2026, 12, 1, 10, 0, tzinfo=dt.timezone.utc)
URL = "https://open.spotify.com/track/abc"


def extended(ms=185000, ts="2026-12-01T10:00:00Z"):
    return {"ts": ts, "ms_played": ms, "master_metadata_track_name": "Song", "master_metadata_album_artist_name": "Band",
            "master_metadata_album_album_name": "Record", "spotify_track_uri": "spotify:track:abc", "ip_addr": "1.2.3.4"}


def read(rows, seen=None):
    return list(s.history(io.BytesIO(json.dumps(rows).encode()), seen or s.Seen()))


class Export(unittest.TestCase):
    def test_extended(self):
        (kind, row), = read([extended()])
        self.assertEqual((kind, row["title"], row["detail"], row["url"]), ("activity", "Listened to Song", "Band | Record | 3m 05s", URL))
        self.assertNotIn("1.2.3.4", str(row))

    def test_basic(self):
        (_, row), = read([{"endTime": "2026-12-01 10:00", "artistName": "Band", "trackName": "Song", "msPlayed": 60000}])
        self.assertEqual((row["ts"], row["detail"]), (AT, "Band | 1m 00s"))

    def test_skips_short_and_already_read(self):
        got = read([extended(ms=1000), extended()], s.Seen([(URL, AT + dt.timedelta(minutes=3))]))
        self.assertEqual([(k, r["count"]) for k, r in got], [("skipped", 1), ("skipped", 1)])

    def test_member_names(self):
        for good in ("Spotify Extended Streaming History/Streaming_History_Audio_2020_0.json", "MyData/StreamingHistory_music_0.json"):
            self.assertTrue(s.MEMBER.search(good), good)
        self.assertFalse(s.MEMBER.search("MyData/Userdata.json"))


class Recent(unittest.TestCase):
    def test_plays_not_in_an_export(self):
        doc = {"items": [{"played_at": "2026-12-01T10:00:00.123Z",
                          "track": {"name": "Song", "artists": [{"name": "A"}, {"name": "B"}], "album": {"name": "Record"},
                                    "external_urls": {"spotify": URL}}}]}
        row, = s.recent(doc, s.Seen())
        self.assertEqual(row["detail"], "A, B | Record")
        self.assertEqual(list(s.recent(doc, s.Seen([(URL, AT - dt.timedelta(minutes=5))]))), [])
        self.assertEqual(len(list(s.recent(doc, s.Seen([(URL, AT - dt.timedelta(hours=1))])))), 1)


if __name__ == "__main__":
    unittest.main()
