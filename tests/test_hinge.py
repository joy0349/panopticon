"""Hinge data archive importer, router classification and the rate arithmetic, with a small synthetic archive."""
import datetime as dt
import json
import os
import pathlib
import sys
import tempfile
import unittest
import zipfile

root = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "importers"), str(root / "router"), str(root / "api")]
import analyze  # noqa: E402
import hinge  # noqa: E402

try:
    import router
except ImportError:  # psycopg is only installed on the server
    router = None

SECRETS = ("SECRETTEXT", "Jane", "jane@example.com", "+15551234567", "Springfield", "match-aaa", "match-bbb", "SECRETCOMMENT")


def csv(header, *rows):
    return "\n".join([",".join(header), *rows, ""])


FILES = {
    "match_likes/match_likes.csv": csv(["timestamp", "comment"],
                                       "2026-12-01T10:00:00.000Z,", "2026-12-01T10:00:00.000Z,SECRETCOMMENT",
                                       "2026-12-02T09:30:00.000Z,"),
    "match_skips/match_skips.csv": csv(["timestamp", "comment"], "2026-12-01T10:01:00.000Z,", "2026-12-02T10:01:00.000Z,"),
    "match_blocks/match_blocks.csv": csv(["timestamp", "comment"], "2026-12-03T10:01:00.000Z,"),
    "match_roses/match_roses.csv": csv(["timestamp", "comment"], "2026-12-03T11:00:00.000Z,SECRETCOMMENT"),
    "chat_message/chat_message.csv": csv(
        ["message", "action", "timestamp", "match_id", "has_quote"],
        "SECRETTEXT hello,received,2026-12-01T12:00:00.000Z,match-aaa,false",
        "SECRETTEXT hi,sent,2026-12-01T12:05:00.000Z,match-aaa,false",
        '"SECRETTEXT, again",sent,2026-12-05T08:00:00.000Z,match-bbb,true',
        "SECRETTEXT bad time,sent,not a time,match-bbb,false",
        "SECRETTEXT odd action,deleted,2026-12-05T09:00:00.000Z,match-bbb,false"),
    "user_history/user_history.csv": csv(["first_name", "email", "phone_number", "hometown", "timestamp"],
                                         "Jane,jane@example.com,+15551234567,Springfield,2026-10-01T00:00:00.000Z"),
    "app_http_requests/app_http_requests.csv": "url\nhttps://example.test/SECRETTEXT\n",
    "user_media/photo.jpg": "not really a picture",
}


def build(tmp, files=FILES, name="export.zip"):
    path = os.path.join(tmp, name)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for member, body in files.items():
            zf.writestr(member, body)
    return path


def rows_of(path):
    out = {}
    units = list(hinge.export(path, "export.zip"))
    for label, parse in units[:-1]:
        out[label] = list(parse())
    return out, units[-1]


def kinds(rows):
    return sorted(r["kind"] for _, r in rows)


class HingeArchive(unittest.TestCase):
    def test_counts_by_kind(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, _ = rows_of(build(tmp))
        self.assertEqual(kinds(out["match_likes.csv"]), ["like"] * 3)
        self.assertEqual(kinds(out["match_skips.csv"]), ["skip"] * 2)
        self.assertEqual(kinds(out["match_blocks.csv"]), ["block"])
        self.assertEqual(kinds(out["match_roses.csv"]), ["rose"])
        # a bad time and an unknown action are skipped; each match's first message makes one new conversation
        self.assertEqual(kinds(out["chat_message.csv"]), ["chat", "chat", "received", "sent", "sent"])
        self.assertTrue(all(k == "hinge_event" for rows in out.values() for k, _ in rows))

    def test_new_conversation_is_at_the_first_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, _ = rows_of(build(tmp))
        chats = sorted(r["ts"] for _, r in out["chat_message.csv"] if r["kind"] == "chat")
        self.assertEqual(chats, [dt.datetime(2026, 12, 1, 12, 0, tzinfo=dt.timezone.utc),
                                 dt.datetime(2026, 12, 5, 8, 0, tzinfo=dt.timezone.utc)])

    def test_same_instant_likes_stay_separate_and_keys_are_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            first, _ = rows_of(build(tmp, name="a.zip"))
            second, _ = rows_of(build(tmp, name="b.zip"))
        keys = [r["dedupe"] for _, r in first["match_likes.csv"]]
        self.assertEqual(len(set(keys)), 3)  # two likes in the same millisecond are two likes
        self.assertEqual(keys, [r["dedupe"] for _, r in second["match_likes.csv"]])  # a later export adds nothing
        every = [r["dedupe"] for rows in first.values() for _, r in rows]
        self.assertEqual(len(every), len(set(every)))

    def test_parsing_again_numbers_events_the_same_way(self):
        with tempfile.TemporaryDirectory() as tmp:
            units = list(hinge.export(build(tmp), "export.zip"))
        label, parse = units[0]
        self.assertEqual([r["dedupe"] for _, r in parse()], [r["dedupe"] for _, r in parse()])

    def test_no_text_names_or_ids_are_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, note = rows_of(build(tmp))
        dump = json.dumps([[k, {**r, "ts": str(r["ts"]), "dedupe": r["dedupe"].hex()}] for rows in out.values() for k, r in rows])
        for secret in SECRETS:
            self.assertNotIn(secret, dump)
        for _, r in (pair for rows in out.values() for pair in rows):
            self.assertEqual(set(r), {"ts", "kind", "dedupe"})
        self.assertIsNone(note[0])
        self.assertIn("not imported", note[1])
        self.assertIn("message text", note[1])

    def test_not_a_hinge_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                list(hinge.export(build(tmp, {"readme.txt": "x"}), "x.zip"))

    def test_only_the_files_present_are_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = build(tmp, {"match_likes/match_likes.csv": FILES["match_likes/match_likes.csv"]})
            out, _ = rows_of(path)
        self.assertEqual(list(out), ["match_likes.csv"])

    @unittest.skipIf(router is None, "needs psycopg")
    def test_router_recognises_the_archive(self):
        names = ["match_likes/match_likes.csv", "user_history/user_history.csv", "chat_message/chat_message.csv"]
        self.assertTrue(router.is_hinge(names))
        self.assertFalse(router.is_hinge(["user_history/user_history.csv"]))  # a lone profile file could be anything
        self.assertFalse(router.is_hinge(["match_likes/match_likes.csv"]))
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(router.classify(pathlib.Path(build(tmp))), "hinge")
            q = build(tmp, {"Takeout/a.json": "{}", **{k: v for k, v in FILES.items() if k.endswith(".csv")}}, name="t.zip")
            self.assertEqual(router.classify(pathlib.Path(q)), "google-takeout")
            d = build(tmp, {"Messages/index.json": "{}", **{k: v for k, v in FILES.items() if k.endswith(".csv")}}, name="d.zip")
            self.assertEqual(router.classify(pathlib.Path(d)), "discord")


class HingeRates(unittest.TestCase):
    DAY = dt.date(2026, 12, 1)

    def series(self, likes, skips, chats):
        return {"hinge_likes": {self.DAY: likes}, "hinge_skips": {self.DAY: skips}, "hinge_chats": {self.DAY: chats}}

    def test_rates_over_the_window(self):
        out = analyze.hinge_rates(self.series(likes=20, skips=80, chats=5))
        self.assertAlmostEqual(out["hinge_like_rate"][self.DAY], 20.0)
        self.assertAlmostEqual(out["hinge_chat_rate"][self.DAY], 25.0)

    def test_a_small_denominator_gives_no_rate(self):
        out = analyze.hinge_rates(self.series(likes=3, skips=6, chats=1))  # 9 decisions, 3 likes: both below ten
        self.assertEqual(out, {"hinge_like_rate": {}, "hinge_chat_rate": {}})
        out = analyze.hinge_rates(self.series(likes=5, skips=95, chats=2))  # enough decisions, too few likes
        self.assertIn(self.DAY, out["hinge_like_rate"])
        self.assertEqual(out["hinge_chat_rate"], {})

    def test_the_window_forgets_old_days(self):
        out = analyze.hinge_rates(self.series(likes=20, skips=80, chats=5))
        later = self.DAY + dt.timedelta(days=analyze.HINGE_WINDOW)
        self.assertNotIn(later, out["hinge_like_rate"])  # the loop stops at the last day with a record
        series = {"hinge_likes": {self.DAY: 20, later: 0}, "hinge_skips": {self.DAY: 80, later: 0}, "hinge_chats": {}}
        out = analyze.hinge_rates(series)
        self.assertIn(later - dt.timedelta(days=1), out["hinge_like_rate"])
        self.assertNotIn(later, out["hinge_like_rate"])  # the first day has left the window: nothing in it

    def test_no_data_no_rates(self):
        self.assertEqual(analyze.hinge_rates({}), {"hinge_like_rate": {}, "hinge_chat_rate": {}})


class HingeStaysFromAsk(unittest.TestCase):
    def test_every_hinge_metric_is_analytics_only_and_not_a_family_of_insights(self):
        import dailystats
        mine = [k for k in dailystats.METRICS if k.startswith("hinge_")]
        self.assertTrue(mine)
        for k in mine:
            self.assertIn(k, dailystats.ANALYTICS_ONLY)

    def test_the_ask_view_and_the_direct_read_leave_hinge_out(self):
        schema = (root / "sql" / "schema.sql").read_text(encoding="utf-8")
        self.assertIn("where metric not like 'hinge\\_%'", schema)
        self.assertNotIn("ask.hinge", schema)
        self.assertNotIn("hinge_events", schema.split("create schema ask;")[1])
        self.assertIn('metric.startswith("hinge_")', (root / "api" / "ask.py").read_text(encoding="utf-8"))
        for name in ("ask.py", "asktools.py", "meaning.py"):
            for folder in ("api", "importers"):
                p = root / folder / name
                if p.exists():
                    self.assertNotIn("hinge_events", p.read_text(encoding="utf-8"), p.name)


if __name__ == "__main__":
    unittest.main()
