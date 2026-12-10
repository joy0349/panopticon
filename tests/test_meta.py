"""Instagram export parser, with synthetic files."""
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "importers"))
import meta  # noqa: E402


def escaped(text):
    """How Meta writes non-ASCII text: each UTF-8 byte as its own character."""
    return text.encode("utf-8").decode("latin-1")


def owner_block(name):
    return {"title": "Owner", "dict": [{"title": "", "dict": [{"label": "Username", "value": name}]}]}


FILES = {
    "personal_information/personal_information/personal_information.json": {"profile_user": [
        {"string_map_data": {"Username": {"value": "me_user"}, "Name": {"value": escaped("M\u00e9")}}}]},
    "your_instagram_activity/messages/inbox/friend_1/message_1.json": {
        "participants": [{"name": escaped("M\u00e9")}, {"name": "Friend"}], "title": "Friend", "messages": [
            {"sender_name": escaped("M\u00e9"), "timestamp_ms": 1796137200000, "content": escaped("hi \U0001F600")},
            {"sender_name": "Friend", "timestamp_ms": 1796137300000, "photos": [{"uri": "x"}]}]},
    "your_instagram_activity/likes/liked_posts.json": [
        {"timestamp": 1796137200, "label_values": [{"label": "URL", "value": "https://example.test/p/1",
                                                    "href": "https://example.test/p/1"}, owner_block("someone")]}],
    "your_instagram_activity/comments/post_comments_1.json": [
        {"string_map_data": {"Comment": {"value": "nice"}, "Media Owner": {"value": "someone"},
                             "Time": {"timestamp": 1796137200}}}],
    "connections/followers_and_following/followers_1.json": [
        {"title": "", "string_list_data": [{"value": "fan", "href": "https://example.test/fan", "timestamp": 1796137200}]}],
    "connections/followers_and_following/following.json": {"relationships_following": [
        {"title": "idol", "string_list_data": [{"href": "https://example.test/idol", "timestamp": 1796137200}]}]},
    "connections/contacts/synced_contacts.json": {"contacts_contact_info": [
        {"string_map_data": {"First Name": {"value": "Test"}, "Contact Information": {"value": "(555) 010-0001"}}}]},
    "your_instagram_activity/threads/following.json": {"x": []},
    "media/posts/a.jpg": "x",
}


class Export(unittest.TestCase):
    def test_export(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "x.zip")
            with zipfile.ZipFile(path, "w") as zf:
                for name, data in FILES.items():
                    zf.writestr(name, json.dumps(data))
            rows = {}
            with zipfile.ZipFile(path) as zf:
                username, display = meta.owner(zf, "x.zip")
                for name in zf.namelist():
                    handler = meta.handler_for(name)
                    if handler:
                        for kind, row in handler(io.BytesIO(zf.read(name)), display):
                            rows.setdefault(kind, []).append(row)
        self.assertEqual((username, display), ("me_user", "M\u00e9"))
        self.assertEqual({k: len(v) for k, v in rows.items()},
                         {"message": 2, "activity": 2, "connection": 2, "contact": 1})
        sent, got = rows["message"]
        self.assertEqual((sent["direction"], sent["contact"], sent["body"]), ("out", "Friend", "hi \U0001F600"))
        self.assertEqual((got["direction"], got["contact"], got["body"]), ("in", "Friend", "[1 photo]"))
        self.assertEqual(rows["activity"][0]["title"], "Liked a post by someone")
        self.assertEqual([c["username"] for c in rows["connection"]], ["fan", "idol"])
        self.assertEqual(rows["contact"][0]["phones"], ["+15550100001"])

    def test_username_from_file_name(self):
        self.assertEqual(meta.FILE_RE.search("instagram-__a_b___-2026-12-03-AbC.zip").group(1), "__a_b___")


if __name__ == "__main__":
    unittest.main()
