import datetime as dt
import pathlib
import sys
import unittest

root = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "importers"), str(root / "api")]

import ask  # noqa: E402
import jellyfin  # noqa: E402
import openwebui  # noqa: E402
import pull  # noqa: E402

UTC = dt.timezone.utc


def item(i, date, **data):
    return {"Id": i, "Type": "Episode", "Name": "t", "RunTimeTicks": 1200 * 10_000_000,
            "UserData": {"LastPlayedDate": date, **data}}


class Jellyfin(unittest.TestCase):
    def test_seven_decimals(self):
        self.assertEqual(jellyfin.when("2026-01-02T03:04:05.1234567Z"), dt.datetime(2026, 1, 2, 3, 4, 5, 123456, tzinfo=UTC))
        self.assertIsNone(jellyfin.when("never"))

    def test_watched_time(self):
        done = jellyfin.row(item("a", "2026-01-01T00:00:00Z", Played=True, PlaybackPositionTicks=0))
        part = jellyfin.row(item("b", "2026-01-01T00:00:00Z", Played=True, PlaybackPositionTicks=300 * 10_000_000))
        self.assertEqual((done["watched_s"], done["finished"], part["watched_s"], part["finished"]), (1200, True, 300, False))
        self.assertIsNone(jellyfin.row({"Id": "c", "UserData": {"Played": True}}))

    def test_every_request_names_the_one_user_and_paging_stops_at_old_plays(self):
        asked = []

        def get(path, **params):
            asked.append((path, params))
            return {"Items": [item(f"{params['startIndex']}-{i}", "2025-01-01T00:00:00Z") for i in range(jellyfin.PAGE)]
                    if params["startIndex"] < 5 * jellyfin.PAGE else []}

        self.assertEqual(jellyfin.fetch(get, "u1", dt.datetime(2026, 1, 1, tzinfo=UTC)), [])
        self.assertEqual({(p, q["userId"]) for p, q in asked}, {("/Items", "u1")})
        self.assertEqual(len(asked), 2)


class OpenWebUI(unittest.TestCase):
    def test_messages(self):
        chat = {"id": "c", "created_at": 1_790_000_000, "chat": {"history": {"messages": {
            "1": {"role": "user", "content": "hello", "timestamp": 1_790_000_001},
            "2": {"role": "assistant", "content": [{"type": "text", "text": "hi"}, {"type": "image_url"}], "model": "m"},
            "3": {"role": "system", "content": "x"}, "4": {"role": "user", "content": "  "}}}}}
        got = openwebui.messages(chat)
        self.assertEqual([(m["role"], m["content"], m["model"]) for m in got], [("user", "hello", None), ("assistant", "hi", "m")])
        self.assertEqual(got[1]["ts"], openwebui.when(1_790_000_000))
        self.assertEqual(openwebui.when(1_790_000_000_000), openwebui.when(1_790_000_000))

    def test_a_chat_without_an_owner_or_with_another_id_is_refused(self):
        for answer in ({"id": "a"}, {"id": "b", "user_id": "me"}, None):
            with self.assertRaises(pull.Refused):
                openwebui.read_chat(lambda path, **kw: answer, "a")
        self.assertEqual(openwebui.read_chat(lambda path, **kw: {"id": "a", "user_id": "me"}, "a")["user_id"], "me")

    def test_listing_asks_only_for_the_users_own_list(self):
        asked = []

        def get(path, **kw):
            asked.append(path)
            return [{"id": "a", "updated_at": 5}] if kw["page"] == 1 else []

        self.assertEqual((openwebui.listing(get), set(asked)), ({"a": 5}, {"/api/v1/chats/list"}))


class Shared(unittest.TestCase):
    def test_secret_and_ask(self):
        self.assertIsNone(pull.secret("A", env={"A": " "}))
        self.assertLessEqual({"watching", "chats"}, set(ask.SOURCES))


if __name__ == "__main__":
    unittest.main()
