import datetime as dt
import pathlib
import sys
import unittest
import zoneinfo

root = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "importers"), str(root / "api")]

import ask  # noqa: E402
import tasks  # noqa: E402
import ticktick  # noqa: E402

UTC = dt.timezone.utc


class Reading(unittest.TestCase):
    def test_token_names(self):
        self.assertIsNone(ticktick.token({"TICKTICK_API_TOKEN": " "}))
        self.assertEqual(ticktick.token({"TICKTICK_API_KEY": "abc\n"}), "abc")

    def test_dates(self):
        self.assertEqual(ticktick.when("2019-11-13T03:00:00+0000"), dt.datetime(2019, 11, 13, 3, tzinfo=UTC))
        self.assertEqual(ticktick.when("2026-03-04T23:58:20.000+0000").second, 20)
        self.assertIsNone(ticktick.when("soon"))
        self.assertEqual(ticktick.stamp(dt.datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)), "2026-01-02T03:04:05.000+0000")

    def test_row(self):
        got = ticktick.row({"id": "a", "projectId": "inbox123", "title": "buy", "status": 0, "completedTime": "2020-01-01T00:00:00+0000",
                            "items": [{"title": "milk"}], "tags": ["home"]}, {})
        self.assertEqual((got["project"], got["content"], got["completed_at"], got["tags"]), ("Inbox", "- milk", None, ["home"]))

    def test_a_full_answer_is_halved_until_it_fits(self):
        start = dt.datetime(2026, 1, 1, tzinfo=UTC)
        have = [(start + dt.timedelta(hours=i), {"id": str(i)}) for i in range(500)]
        asked = []

        def call(method, path, body):
            a, b = ticktick.when(body["startDate"]), ticktick.when(body["endDate"])
            asked.append((a, b))
            return [t for at, t in have if a <= at <= b][:ticktick.PAGE]

        got = {t["id"] for t in ticktick.completed(call, start, start + dt.timedelta(days=30))}
        self.assertEqual(len(got), 500)
        self.assertGreater(len(asked), 3)

    def test_fetch_includes_the_inbox(self):
        def call(method, path, body=None):
            if path == "/project":
                return [{"id": "p1", "name": "Work"}]
            if path.endswith("/data"):
                return {"tasks": [{"id": path.split("/")[2], "title": "t"}]}
            return [{"id": "done1"}]

        now = dt.datetime(2026, 5, 1, tzinfo=UTC)
        lists, still_open, done = ticktick.fetch(call, now - dt.timedelta(days=10), now)
        self.assertEqual((lists, sorted(still_open), done["done1"]["status"]), ({"p1": "Work"}, ["inbox", "p1"], 2))

    def test_no_projects_is_not_an_empty_account(self):
        with self.assertRaises(ticktick.Refused):
            ticktick.fetch(lambda *a: None, ticktick.FIRST_DAY, ticktick.FIRST_DAY)


class Days(unittest.TestCase):

    def task(self, **kw):
        return {"title": "t", "priority": 0, "status": 0, "due_at": None, "start_at": None, "completed_at": None,
                "all_day": False, "tz": None, **kw}

    def test_agenda(self):
        today = dt.date(2026, 6, 10)
        at = lambda d: self.task(due_at=dt.datetime(2026, 6, d, 12, tzinfo=UTC))
        got = tasks.agenda([at(1), at(10), at(20), at(30), self.task()], today, UTC)
        self.assertEqual([len(got[k]) for k in ("overdue", "today", "upcoming", "later", "undated")], [1, 1, 1, 1, 1])

    def test_on_day(self):
        day = dt.date(2026, 6, 10)
        noon = dt.datetime(2026, 6, 10, 12, tzinfo=UTC)
        rows = [self.task(due_at=noon), self.task(status=2, completed_at=noon), self.task(status=2, due_at=noon,
                completed_at=noon + dt.timedelta(days=1))]
        self.assertEqual([r["done"] for r in tasks.on_day(rows, day, UTC)], [True, False])


    def test_ask_knows_tasks(self):
        self.assertIn("tasks", ask.SOURCES)


if __name__ == "__main__":
    unittest.main()
