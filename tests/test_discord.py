"""Discord data package importer, with a small synthetic package."""
import datetime as dt
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "importers"))
import discord  # noqa: E402

ME, FRIEND, STRANGER = "100", "200", "300"


def event(kind, ts, **more):
    return json.dumps({"event_type": kind, "timestamp": json.dumps(ts), "user_id": ME, "ip": "203.0.113.9", **more},
                      separators=(",", ":"))  # as the package writes it


EVENTS = "\n".join([
    event("session_start", "2026-12-01T10:00:00Z", session="s1"),
    event("session_end", "2026-12-01T10:30:00Z", session="s1"),
    event("running_game_heartbeat", "2026-12-01T11:00:00Z", game_name="Chess", game_id="g1", client_heartbeat_session_id="h1"),
    event("running_game_heartbeat", "2026-12-01T11:10:00Z", game_name="Chess", game_id="g1", client_heartbeat_session_id="h1"),
    event("leave_voice_channel", "2026-12-01T12:00:00Z", channel_id="1002", guild_id="9", duration="600"),
    event("ad_decision_stage_decision", "2026-12-01T12:01:00Z"),
    event("ad_decision_stage_decision", "2026-12-01T12:02:00Z"),
    "",
])

FILES = {
    "README.txt": "hello",
    "Account/user.json": {
        "id": ME, "username": "Me_User", "email": "me@example.com", "phone": "+15550100000", "ip": "203.0.113.9",
        "relationships": [{"id": FRIEND, "type": "FRIEND", "user": {"username": "pal", "global_name": "Pal Name"}},
                          {"id": "400", "type": "PENDING_OUTGOING", "user": {"username": "maybe", "global_name": None}}],
        "user_activity_application_statistics": [{"application_id": "g1", "last_played_at": "2026-12-01T11:10:00Z", "total_duration": 7200}],
    },
    "Account/user_data_exports/discord_billing/payment_sources.json": [{"card": "4111111111111111"}],
    "Messages/index.json": {"1000": "Direct Message with pal", "1001": "Direct Message with stranger", "1002": "Unknown channel, Test Server",
                            "1003": None},
    "Messages/c1000/channel.json": {"id": "1000", "type": "DM", "recipients": [ME, FRIEND]},
    "Messages/c1000/messages.json": [
        {"ID": 1, "Timestamp": "2026-12-03 22:45:17", "Contents": "hello there", "Attachments": ""},
        {"ID": 2, "Timestamp": "2026-12-03 22:46:00", "Contents": "", "Attachments": "https://cdn.example/a/pic.png?ex=1 https://cdn.example/a/b.jpg"},
        {"ID": 3, "Timestamp": "2026-12-03 22:47:00", "Contents": "", "Attachments": ""}],
    "Messages/c1001/channel.json": {"id": "1001", "type": "DM", "recipients": [ME, STRANGER]},
    "Messages/c1001/messages.json": [{"ID": 4, "Timestamp": "2026-12-04T01:00:00.5+00:00", "Contents": "hey", "Attachments": ""}],
    "Messages/c1002/channel.json": {"id": "1002", "type": "GUILD_TEXT"},
    "Messages/c1002/messages.json": [{"ID": 5, "Timestamp": "2026-12-05 09:00:00", "Contents": "gg", "Attachments": ""}],
    "Messages/c1003/channel.json": {"id": "1003", "type": "GROUP_DM", "recipients": [ME, FRIEND, STRANGER]},
    "Messages/c1003/messages.csv": "ID,Timestamp,Contents,Attachments\r\n6,2026-12-06 08:00:00,\"hi, all\",\r\n",
    "Servers/index.json": {"9": "Test Server"},
    "Servers/9/channels.json": [{"id": "1002", "type": 0, "name": "general"}],
    "Servers/9/audit-log.json": [],
    "Support_Tickets/tickets.json": [{"id": "1234567890123456789", "subject": "Help", "description": "it broke"}],
    "Ads/traits.json": {"x": 1},
    "Activity/analytics/events-2026-00000-of-00001.json": EVENTS,
}


def package(files=FILES):
    fd, path = tempfile.mkstemp(suffix=".zip")
    os.close(fd)
    with zipfile.ZipFile(path, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content if isinstance(content, str) else json.dumps(content))
    return path


def run(path):
    """All rows an import would load, and the closing remark."""
    rows, note = [], None
    for label, parse in discord.export(path, "package.zip"):
        if label is None:
            note = parse
        else:
            rows += list(parse())
    return rows, note


class DiscordTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path = package()
        cls.rows, cls.note = run(cls.path)

    @classmethod
    def tearDownClass(cls):
        os.unlink(cls.path)

    def of(self, kind, **where):
        return [r for k, r in self.rows if k == kind and all(r.get(a) == b for a, b in where.items())]

    def test_owner_is_the_username(self):
        with zipfile.ZipFile(self.path) as zf:
            self.assertEqual(discord.owner(zf), "me_user")

    def test_dm_messages_belong_to_the_other_person(self):
        dm = self.of("message", address=f"dm:{FRIEND}")
        self.assertEqual([m["body"] for m in dm], ["hello there", "[2 attachments: pic.png, b.jpg]"])  # the empty one is dropped
        self.assertTrue(all(m["direction"] == "out" and m["channel"] == "discord" and m["contact"] == "Pal Name" for m in dm))
        self.assertEqual(dm[0]["ts"], dt.datetime(2026, 12, 3, 22, 45, 17, tzinfo=dt.timezone.utc))

    def test_unnamed_dm_falls_back_to_the_index_name(self):
        self.assertEqual(self.of("message", address=f"dm:{STRANGER}")[0]["contact"], "stranger")

    def test_server_and_group_messages_are_not_one_persons(self):
        guild = self.of("message", address="1002")[0]
        self.assertEqual(guild["contact"], "Test Server / #general")
        group = self.of("message", address="1003")[0]  # the old CSV layout
        self.assertEqual(group["body"], "hi, all")
        self.assertEqual(group["contact"], "Pal Name, 300")

    def test_channels_name_who_a_dm_is_with(self):
        dm = self.of("discord_channel", id="1000")[0]
        self.assertEqual((dm["type"], dm["other_id"], dm["other_name"]), ("DM", FRIEND, "Pal Name"))
        self.assertEqual(self.of("discord_channel", id="1001")[0]["other_name"], "stranger")
        self.assertEqual(self.of("discord_channel", id="1002")[0]["guild_name"], "Test Server")

    def test_friends_become_connections(self):
        found = {r["username"]: r for r in self.of("connection")}
        self.assertEqual(found["pal"]["relation"], "friend")
        self.assertEqual(found["pal"]["name"], "Pal Name")
        self.assertTrue(found["pal"]["url"].endswith(f"/{FRIEND}"))
        self.assertEqual(found["maybe"]["relation"], "request sent")
        self.assertTrue(all(r["source"] == "discord" for r in found.values()))

    def test_telemetry_is_reduced(self):
        products = {r["product"]: r for r in self.of("activity")}
        self.assertEqual(products["discord session"]["detail"], "30 min")
        self.assertIn("2 heartbeats over 10 min", products["discord game"]["detail"])
        self.assertEqual(products["discord game"]["title"], "Chess")
        self.assertEqual(products["discord voice"]["detail"], "10 min")
        self.assertEqual(products["discord voice"]["title"], "Test Server / #general")
        self.assertEqual(products["discord game total"]["title"], "Chess")  # named from the heartbeats
        self.assertIn("120 min in all", products["discord game total"]["detail"])
        self.assertEqual(products["discord support ticket"]["title"], "Help")

    def test_sensitive_fields_are_never_read_into_rows(self):
        text = json.dumps([[k, {a: str(b) for a, b in r.items()}] for k, r in self.rows])
        for secret in ("4111111111111111", "me@example.com", "+15550100000", "203.0.113.9"):
            self.assertNotIn(secret, text)

    def test_the_note_names_what_was_left_out(self):
        self.assertIn("billing and payment sources", self.note)
        self.assertIn("ad_decision_stage_decision (2)", self.note)

    def test_rows_are_stable_between_runs(self):
        again, _ = run(self.path)
        keys = lambda rows: sorted(r["dedupe"].hex() for k, r in rows if "dedupe" in r)
        self.assertEqual(keys(again), keys(self.rows))

    def test_not_a_discord_package(self):
        path = package({"Messages/index.json": {}})
        try:
            with self.assertRaises(ValueError):
                run(path)
        finally:
            os.unlink(path)


if __name__ == "__main__":
    unittest.main()
