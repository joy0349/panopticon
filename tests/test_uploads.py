"""Resumable upload chunks, including two requests writing the same upload at once."""
import asyncio
import os
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "api"))
import uploads  # noqa: E402

DATA = bytes(range(256)) * 40


async def pieces(data, size=1000):
    for i in range(0, len(data), size):
        await asyncio.sleep(0)  # lets the other writer run before and between chunks
        yield data[i:i + size]


class Uploads(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.part = pathlib.Path(self.tmp.name) / "x.part"
        self.part.touch()

    def tearDown(self):
        self.tmp.cleanup()

    def test_resumes_where_it_stopped(self):
        asyncio.run(uploads.receive(self.part, len(DATA), 0, pieces(DATA[:3000])))
        end, elsewhere = asyncio.run(uploads.receive(self.part, len(DATA), 3000, pieces(DATA[3000:])))
        self.assertEqual((end, elsewhere), (len(DATA), False))
        self.assertEqual(self.part.read_bytes(), DATA)

    def test_two_writers_at_once_leave_the_file_intact(self):
        async def both():
            return await asyncio.gather(uploads.receive(self.part, len(DATA), 0, pieces(DATA, 1000)),
                                        uploads.receive(self.part, len(DATA), 0, pieces(DATA, 700)))
        ends = asyncio.run(both())
        self.assertEqual([e for e, _ in ends], [len(DATA)] * 2)
        self.assertEqual(self.part.read_bytes(), DATA)

    def test_wrong_start_and_too_much_data(self):
        with self.assertRaises(uploads.Mismatch):
            asyncio.run(uploads.receive(self.part, len(DATA), 5, pieces(DATA)))
        with self.assertRaises(uploads.TooLong):
            asyncio.run(uploads.receive(self.part, 100, 0, pieces(DATA)))

    def test_overlong_file_is_thrown_away(self):
        self.part.write_bytes(DATA)
        with self.assertRaises(uploads.Gone):
            uploads.offset(self.part, 100)
        self.assertFalse(self.part.exists())


class Sweep(unittest.TestCase):
    def test_only_stale_uploads_are_dropped(self):
        with tempfile.TemporaryDirectory() as d:
            inc = pathlib.Path(d)
            for name in ("old", "new"):
                (inc / f"{name}.part").write_bytes(b"x")
                (inc / f"{name}.json").write_text("{}")
            (inc / "orphan.json").write_text("{}")
            now = 1_000_000.0
            os.utime(inc / "old.part", (now - 8 * 86400, now - 8 * 86400))
            os.utime(inc / "orphan.json", (now - 8 * 86400, now - 8 * 86400))
            os.utime(inc / "new.part", (now - 3600, now - 3600))
            os.utime(inc / "new.json", (now - 3600, now - 3600))
            self.assertEqual(uploads.sweep(inc, now=now), 1)
            self.assertEqual(sorted(p.name for p in inc.iterdir()), ["new.json", "new.part"])


if __name__ == "__main__":
    unittest.main()
