"""Social-export face indexing, with a made-up archive."""
import io
import json
import os
import sys
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "importers"))
import social_faces  # noqa: E402

INBOX = "your_instagram_activity/messages/inbox/friend_1"


def archive():
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as zf:
        zf.writestr(f"{INBOX}/message_1.json", json.dumps({
            "title": "Friend", "participants": [{"name": "Friend"}],
            "messages": [{"sender_name": "Friend", "timestamp_ms": 1_700_000_000_000,
                          "photos": [{"uri": f"{INBOX}/photos/1.jpg"}]}]}))
        zf.writestr("your_instagram_activity/media/posts_1.json", json.dumps([
            {"title": "caption", "creation_timestamp": 1_600_000_000, "media": [{"uri": "media/posts/a.webp"}]}]))
    return zipfile.ZipFile(raw)


class Context(unittest.TestCase):
    def test_messages_and_posts(self):
        known = social_faces.context(archive())
        message = social_faces.describe(f"{INBOX}/photos/1.jpg", known)
        self.assertEqual((message["kind"], message["thread"], message["sender"], message["taken"].year),
                         ("message", "Friend", "Friend", 2023))
        post = social_faces.describe("media/posts/a.webp", known)
        self.assertEqual((post["kind"], post["title"], post["taken"].year), ("posts", "caption", 2020))

    def test_unmentioned(self):
        self.assertEqual(social_faces.describe(f"{INBOX}/photos/2.jpg", {})["thread"], "friend")
        self.assertEqual(social_faces.describe("media/other/b.jpg", {})["kind"], "media")

    def test_pictures_only(self):
        self.assertTrue(social_faces.is_picture("media/other/b.WEBP"))
        self.assertFalse(social_faces.is_picture(f"x/messages/stickers_used/s.png"))
        self.assertFalse(social_faces.is_picture(f"{INBOX}/message_1.json"))


class Faces(unittest.TestCase):
    def test_small_faces_dropped(self):
        def face(side):
            return {"boundingBox": {"x1": 0, "y1": 0, "x2": side, "y2": side}, "score": 0.9, "embedding": "[1]"}
        kept = social_faces.faces_in({"imageWidth": 200, "imageHeight": 100, "facial-recognition": [face(50), face(10)]})
        self.assertEqual([f["box"] for f in kept], [[0, 0, 0.25, 0.5]])


if __name__ == "__main__":
    unittest.main()
