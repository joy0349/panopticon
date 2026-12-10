import datetime as dt
import pathlib
import sys
import unittest

root = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "api"), str(root / "importers")]

import phone  # noqa: E402
import phone_dedupe as d  # noqa: E402

AT = dt.datetime(2026, 12, 5, 12, tzinfo=dt.timezone.utc)


def note(package, title, body, minute=0, i=1, kind="notification"):
    return {"id": i, "ts": AT + dt.timedelta(minutes=minute), "package": package, "title": title, "body": body, "kind": kind, "copy_of": None}


def found(**kw):
    return {k: d.Records(kw.get(k, [])) for k in ("sms", "instagram", "calls", "spotify", "mail")}


class Ingest(unittest.TestCase):
    def test_codes_and_secret_apps_are_hidden(self):
        self.assertEqual(phone.redact("com.bank", "Bank", "Your verification code is 482913")[1], "Your verification code is [code hidden]")
        self.assertEqual(phone.redact("com.google.android.gm", "G", "G-204881 is your sign-in code")[1], "[code hidden] is your sign-in code")
        self.assertEqual(phone.redact("com.x", "t", "open https://x.y/reset?token=abc now")[1], "open [link hidden] now")
        self.assertEqual(phone.redact("com.google.android.apps.authenticator2", "A", "123456"), ("", "[hidden: password or sign-in app]"))
        self.assertEqual(phone.redact("com.shop", "Order", "Order 12345 shipped")[1], "Order 12345 shipped")

    def test_parse(self):
        sent = {"kind": "notification", "ts": "2026-12-05T12:00:00Z", "package": "a.b", "title": "t", "text": "x"}
        a, b = phone.parse({"events": [sent, sent]})
        self.assertEqual(a["dedupe"], b["dedupe"])
        day = {"kind": "data_use", "ts": "2026-12-05T00:00:00Z", "package": "a.b"}
        one, two = phone.parse({"events": [{**day, "data": {"wifi": 1}}, {**day, "data": {"wifi": 2}}]})
        self.assertEqual(one["dedupe"], two["dedupe"])
        for bad in ({}, {"events": [{**sent, "kind": "x"}]}, {"events": [{**sent, "ts": "2026-12-05T12:00:00"}]}):
            with self.assertRaises(ValueError):
                phone.parse(bad)


class Copies(unittest.TestCase):
    def test_texts_instagram_mail_calls_and_music(self):
        have = found(sms=[(AT, "See you at the station at six")], instagram=[(AT, "ok")],
                     mail=[(AT - dt.timedelta(hours=2), "Your order has shipped")], calls=[(AT, "")],
                     spotify=[(AT, "Listened to Song")])
        self.assertEqual(d.match(note("com.samsung.android.messaging", "Sam", "See you at the station at six"), have), "message")
        self.assertEqual(d.match(note("com.instagram.android", "me", "sam: ok"), have), "message")
        self.assertIsNone(d.match(note("com.instagram.android", "me", "sam liked your photo"), have))
        self.assertEqual(d.match(note("ch.protonmail.android", "Shop", "Your order has shipped"), have), "email")
        self.assertIsNone(d.match(note("ch.protonmail.android", "Shop", "Something else entirely"), have))
        self.assertEqual(d.match(note("com.samsung.android.dialer", "Missed call", "Sam"), have), "call")
        self.assertEqual(d.match(note("com.spotify.music", "Song", "Band", kind="media"), have), "spotify")
        self.assertIsNone(d.match(note("com.samsung.android.messaging", "Sam", "See you at the station at six", minute=90), have))

    def test_the_same_news_twice(self):
        rows = [note("ch.protonmail.android", "Shop", "Your order has shipped", i=1),
                note("com.google.android.gm", "Shop Inc", "Your order has shipped", minute=2, i=2),
                note("com.x", "A", "Dinner is ready now", minute=3, i=3),
                note("com.x", "B", "Dinner is ready now", minute=4, i=4),
                note("com.x", "A", "Dinner is ready now", minute=40, i=5)]
        self.assertEqual(d.repeats(rows), [2])


if __name__ == "__main__":
    unittest.main()
