import datetime as dt
import pathlib
import sys
import unittest
from unittest import mock

root = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "importers"), str(root / "api")]

import ask  # noqa: E402
import llm  # noqa: E402
import meaning  # noqa: E402


class Pieces(unittest.TestCase):
    def test_a_day_of_talk_names_who_said_what(self):
        who, got = meaning.conversation([("out", "Sam", "+1555", "lunch?"), ("in", "Sam", "+1555", "yes https://x.example/a")])
        self.assertEqual((who, got), ("Sam", ["Messages with Sam\nI: lunch?\nSam: yes"]))

    def test_a_long_day_is_cut_into_a_few_pieces(self):
        got = meaning.chunks("h", ["x" * 500] * 20)
        self.assertEqual(len(got), meaning.MOST)
        self.assertTrue(all(len(p) <= meaning.CHUNK + 2 for p in got))

    def test_no_piece_is_longer_than_the_model_takes(self):
        self.assertLessEqual(len(meaning.mail("a" * 900, "b" * 900, "c" * 9000)), meaning.WHOLE)


class Indexing(unittest.TestCase):
    def test_only_new_or_changed_newest_first_and_gone_removed(self):
        day = lambda n: dt.datetime(2026, 1, n, tzinfo=dt.timezone.utc)
        wanted = [("task", "1", 0, day(1), "same"), ("task", "2", 0, day(2), "changed"), ("task", "3", 0, day(3), "new")]
        have = {("task", "1", 0): meaning.digest("same"), ("task", "2", 0): meaning.digest("before"),
                ("task", "9", 0): b"x", ("proton", "m", 0): b"x"}
        todo, gone = meaning.plan(wanted, have, {"task"})
        self.assertEqual(([w[1] for w in todo], gone), (["3", "2"], [("task", "9", 0)]))

    def test_one_refused_piece_does_not_stop_the_rest(self):
        def fake(texts, timeout=0):
            if "bad" in texts:
                raise llm.Rejected("no")
            return [[1.0] for _ in texts]
        with mock.patch.object(llm, "embed", fake):
            self.assertEqual(meaning.vectors(["a", "bad", "c"]), [[1.0], None, [1.0]])


class Blend(unittest.TestCase):
    def test_in_turn_and_once_each(self):
        r = lambda t: {"kind": "k", "title": t}
        self.assertEqual([x["title"] for x in ask.blend([r("a"), r("b")], [r("b"), r("c"), r("d")])], ["a", "b", "c", "d"])


if __name__ == "__main__":
    unittest.main()
