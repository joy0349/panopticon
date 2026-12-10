"""LinkedIn data archive importer and router classification, with a small synthetic archive."""
import datetime as dt
import os
import pathlib
import sys
import tempfile
import unittest
import zipfile

for d in ("importers", "router"):
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", d))
import linkedin  # noqa: E402

try:
    import router
except ImportError:  # psycopg is only installed on the server
    router = None

ME, ANN, BO = "https://www.linkedin.com/in/me", "https://www.linkedin.com/in/Ann-Lee-123", "https://www.linkedin.com/in/bo"
CONNECTIONS = ('Notes:\n"When exporting your connection data, some email addresses are missing."\n\n'
               "First Name,Last Name,URL,Email Address,Company,Position,Connected On\n"
               f'Ann,Lee,{ANN}/,ann@example.test,"Acme, Inc",Engineer,05 Mar 2021\n'
               "No,Url,,,,,01 Jan 2020\n")
HEAD = "CONVERSATION ID,CONVERSATION TITLE,FROM,SENDER PROFILE URL,TO,RECIPIENT PROFILE URLS,DATE,SUBJECT,CONTENT,FOLDER,ATTACHMENTS\n"
MESSAGES = HEAD + "\n".join([
    f'c1,,Me,{ME},Ann Lee,{ANN},2023-05-01 12:34:56 UTC,,"hi,\nthere",SENT,',                 # out, one to one
    f'c1,,Ann Lee,{ANN},Me,{ME},2023-05-01 13:00:00 UTC,Re: hi,hello back,INBOX,',            # in, with subject
    f'c2,Team,Bo,{BO},"Me, Ann Lee","{ME},{ANN}",2023-06-01 09:00:00 UTC,,group note,INBOX,',  # group
    f'c1,,Ann Lee,{ANN},Me,{ME},2023-05-01 14:00:00 UTC,,,INBOX,',                            # empty: skipped
    f'c1,,Ann Lee,{ANN},Me,{ME},not a date,,bad date,INBOX,',                                 # bad date: skipped
]) + "\n"


def build(tmp, members):
    path = os.path.join(tmp, "export.zip")
    with zipfile.ZipFile(path, "w") as z:
        for name, text in members.items():
            z.writestr(name, text)
    return path


def rows_of(path):
    units = list(linkedin.export(path, "export.zip"))
    note = [parse for label, parse in units if label is None]
    return {label: list(parse()) for label, parse in units if label is not None}, note


class LinkedIn(unittest.TestCase):
    def test_connections_and_messages(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = build(tmp, {"Connections.csv": "﻿" + CONNECTIONS, "sub/messages.csv": MESSAGES, "Ads Clicked.csv": "a,b,c\n"})
            units, note = rows_of(path)
            with zipfile.ZipFile(path) as zf:
                self.assertEqual(linkedin.owner(zf), "me")  # in every conversation
        (kind, conn), = units["Connections.csv"]
        self.assertEqual((kind, conn["username"], conn["name"], conn["url"], conn["relation"]),
                         ("connection", "ann-lee-123", "Ann Lee", "https://www.linkedin.com/in/ann-lee-123", "connection"))
        self.assertEqual(conn["since"], dt.datetime(2021, 3, 5, tzinfo=dt.timezone.utc))
        sent, got, group = [r for _, r in units["messages.csv"]]
        self.assertEqual((sent["direction"], sent["address"], sent["contact"], sent["body"]), ("out", "li:ann-lee-123", "Ann Lee", "hi,\nthere"))
        self.assertEqual((got["direction"], got["address"], got["body"]), ("in", "li:ann-lee-123", "Re: hi\nhello back"))
        self.assertEqual((group["direction"], group["address"], group["contact"]), ("in", "li-conv:c2", "Bo"))
        self.assertEqual(sent["ts"], dt.datetime(2023, 5, 1, 12, 34, 56, tzinfo=dt.timezone.utc))
        self.assertEqual(len({r["dedupe"] for _, r in units["messages.csv"]}), 3)
        self.assertIn("not imported", note[0])

    def test_dedupe_is_stable_between_exports(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = rows_of(build(tmp, {"Connections.csv": CONNECTIONS, "messages.csv": MESSAGES}))[0]
        with tempfile.TemporaryDirectory() as tmp:
            b = rows_of(build(tmp, {"Connections.csv": CONNECTIONS, "messages.csv": MESSAGES}))[0]
        self.assertEqual([r["dedupe"] for _, r in a["messages.csv"]], [r["dedupe"] for _, r in b["messages.csv"]])
        self.assertEqual([r["dedupe"] for _, r in a["Connections.csv"]], [r["dedupe"] for _, r in b["Connections.csv"]])

    def test_without_messages_there_is_no_owner_and_direction_is_other(self):
        self.assertIsNone(linkedin.owner_of([]))
        tie = [{"conversation id": "c1", "sender profile url": ME, "recipient profile urls": ANN}]
        self.assertIsNone(linkedin.owner_of(tie))  # two profiles, one conversation: unknown, not a guess
        self.assertEqual(linkedin.owner_of([{**tie[0], "folder": "SENT"}]), "me")  # unless the SENT folder says
        rows = list(linkedin.message_rows(tie and [{"conversation id": "c1", "sender profile url": ME, "recipient profile urls": ANN,
                                                   "date": "2023-05-01 12:00:00 UTC", "content": "x", "from": "Me"}], None))
        self.assertEqual(rows[0][1]["direction"], "other")

    def test_not_a_linkedin_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                list(linkedin.export(build(tmp, {"readme.txt": "x"}), "x.zip"))

    @unittest.skipIf(router is None, "needs psycopg")
    def test_router_recognises_the_archive(self):
        self.assertTrue(router.is_linkedin(["Connections.csv", "Profile.csv", "Skills.csv"]))
        self.assertTrue(router.is_linkedin(["Basic_LinkedInDataExport/Connections.csv", "Basic_LinkedInDataExport/messages.csv"]))
        self.assertFalse(router.is_linkedin(["Connections.csv"]))  # a lone CSV could be anything
        self.assertFalse(router.is_linkedin(["Takeout/x.json"]))
        with tempfile.TemporaryDirectory() as tmp:
            p = build(tmp, {"Connections.csv": CONNECTIONS, "Profile.csv": "a,b,c\n"})
            self.assertEqual(router.classify(pathlib.Path(p)), "linkedin")
            q = build(tmp, {"Takeout/a.json": "{}", "Connections.csv": CONNECTIONS, "Profile.csv": "a,b,c\n"})
            self.assertEqual(router.classify(pathlib.Path(q)), "google-takeout")


if __name__ == "__main__":
    unittest.main()
