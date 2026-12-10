import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "importers"), str(ROOT / "router")]

import pst  # noqa: E402

try:
    import router
except ImportError:  # pragma: no cover (no psycopg)
    router = None

ME = "me@example.com"


def eml(sender, to, subject, day=1, message_id=None, boundary="a"):
    head = f"From: Someone <{sender}>\nTo: {to}\nSubject: {subject}\nDate: Mon, {day} Jun 2020 12:00:00 +0000\n"
    if message_id:
        head += f"Message-ID: <{message_id}>\n"
    return (head + f'MIME-Version: 1.0\nContent-Type: multipart/mixed; boundary="{boundary}"\n\n'
            f"--{boundary}\nContent-Type: text/plain\n\nhello {subject}\n--{boundary}--\n").encode()


def mailbox(boundary="a"):
    """What readpst would write: {path: bytes}."""
    files = {f"Data/Sent Items/{n}.eml": eml(ME, "friend@example.org", f"out {n}", n, boundary=boundary) for n in range(1, 6)}
    files["Data/Inbox/1.eml"] = eml("friend@example.org", ME, "in", message_id="x@y", boundary=boundary)
    files["Data/Inbox/Kept/1.eml"] = eml(ME, ME, "note to self", boundary=boundary)
    files["Data/Deleted Items/1.eml"] = eml("shop@example.net", ME, "binned", boundary=boundary)
    files["Data/Junk E-mail/1.eml"] = eml("spam@example.net", ME, "win", boundary=boundary)
    files["Data/Drafts/1.eml"] = eml(ME, "friend@example.org", "draft", boundary=boundary)
    files["Data/Inbox/2.eml"] = b"Subject: no date\n\nx\n"
    return files


class PstTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = pathlib.Path(self.tmp.name) / "old.pst"
        self.file.write_bytes(b"!BDN" + bytes(100))
        self.scratch = pathlib.Path(self.tmp.name) / "scratch"
        self.scratch.mkdir()

    def run_export(self, files):
        def fake(path, out):
            for rel, raw in files.items():
                target = pathlib.Path(out) / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(raw)

        rows, notes, note = [], [], None
        with mock.patch.object(pst, "extract", fake):
            for label, parse in pst.export(str(self.file), "old.pst", scratch=str(self.scratch)):
                if label is None:
                    note = parse
                    continue
                for key, row in parse():
                    (rows if key == "email" else notes).append(row)
        return {r["subject"]: r for r in rows}, notes, note

    def test_folders_set_direction_trash_and_spam(self):
        rows, notes, note = self.run_export(mailbox())
        self.assertEqual(rows["out 1"]["direction"], "sent")
        self.assertEqual(rows["in"]["direction"], "received")
        self.assertEqual(rows["note to self"]["direction"], "sent")  # from the owner, outside Sent
        self.assertTrue(rows["binned"]["is_trash"])
        self.assertTrue(rows["win"]["is_spam"])
        self.assertEqual(rows["note to self"]["labels"], ["Inbox", "Kept"])
        self.assertEqual({r["source"] for r in rows.values()}, {"outlook"})
        self.assertNotIn("draft", rows)
        self.assertIn("1 drafts or unsent", note)
        self.assertEqual(notes, [{"what": "mail messages without a usable date", "count": 1}])
        self.assertEqual(list(self.scratch.iterdir()), [])  # the unpacked mail is gone

    def test_folders_without_a_top_folder(self):
        files = {k.removeprefix("Data/"): v for k, v in mailbox().items()}
        files["Deleted Items/Old/1.eml"] = eml("shop@example.net", ME, "older bin")
        files["Sent Items/2019/1.eml"] = eml("other@example.com", "friend@example.org", "filed away")
        rows = self.run_export(files)[0]
        self.assertTrue(rows["older bin"]["is_trash"])
        self.assertEqual(rows["older bin"]["labels"], ["Deleted Items", "Old"])
        self.assertEqual(rows["filed away"]["direction"], "sent")
        self.assertNotIn("draft", rows)

    def test_sent_copies_without_an_address_are_from_the_owner(self):
        files = mailbox()
        files["Data/Sent Items/9.eml"] = eml("MAILER-DAEMON", "friend@example.org", "no address", 9)
        files["Data/Inbox/9.eml"] = eml("MAILER-DAEMON", ME, "bounce", 9)
        rows = self.run_export(files)[0]
        self.assertEqual(rows["no address"]["from_addr"], ME)
        self.assertIsNone(rows["bounce"]["from_addr"])

    def test_readpst_runs_without_parallel_jobs(self):
        done = mock.Mock(returncode=0)
        with mock.patch("shutil.which", return_value="readpst"), mock.patch("subprocess.run", return_value=done) as run:
            pst.extract("a.pst", "out")
        self.assertIn("-j0", run.call_args.args[0])

    def test_the_sent_copy_comes_before_an_archived_one(self):
        files = {"Data/Archive/1.eml": eml("MAILER-DAEMON", "friend@example.org", "twice", message_id="t@t"),
                 "Data/Sent Items/1.eml": eml("MAILER-DAEMON", "friend@example.org", "twice", message_id="t@t")}

        def fake(path, out):
            for rel, raw in files.items():
                (pathlib.Path(out) / rel).parent.mkdir(parents=True, exist_ok=True)
                (pathlib.Path(out) / rel).write_bytes(raw)

        with mock.patch.object(pst, "extract", fake):
            labels = [label for label, parse in pst.export(str(self.file), "old.pst", scratch=str(self.scratch)) if label]
        self.assertEqual(labels, ["Sent Items", "Archive"])

    def test_names_only_recipients_are_matched_when_unambiguous(self):
        def named(sender, subject):
            return (f'From: {sender}\nTo: me@example.com\nSubject: {subject}\nDate: Mon, 1 Jun 2020 12:00:00 +0000\n\nx\n').encode()

        files = mailbox()
        files["Data/Archive/1.eml"] = named('"Doe, Jane" <jane@example.org>', "a")
        files["Data/Archive/2.eml"] = named('"Sam Lee" <sam@example.org>', "b")
        files["Data/Archive/3.eml"] = named('"Pat Kim" <pat@one.example>', "c")
        files["Data/Archive/4.eml"] = named('"Pat Kim" <pat@two.example>', "d")
        for n, to in ((11, "Doe, Jane"), (12, "'Sam Lee'; Doe, Jane; Nobody"), (13, "Pat Kim"), (14, "Sam Lee, Doe, Jane")):
            files[f"Data/Sent Items/{n}.eml"] = eml(ME, to, f"to {n}", n)
        rows = self.run_export(files)[0]
        self.assertEqual(rows["to 11"]["to_addrs"], ["jane@example.org"])
        self.assertEqual(rows["to 12"]["to_addrs"], ["sam@example.org", "jane@example.org"])
        self.assertEqual(rows["to 13"]["to_addrs"], [])  # two people of that name
        self.assertEqual(rows["to 14"]["to_addrs"], [])  # commas are not split
        self.assertEqual(rows["to 11"]["message_id"],
                         self.run_export({k: v for k, v in files.items() if "Archive" not in k})[0]["to 11"]["message_id"])

    def test_message_ids_repeat_on_a_second_run(self):
        first = self.run_export(mailbox("a"))[0]
        second = self.run_export(mailbox("zzz"))[0]  # new MIME boundaries
        self.assertEqual({k: v["message_id"] for k, v in first.items()}, {k: v["message_id"] for k, v in second.items()})
        self.assertEqual(first["in"]["message_id"], "x@y")
        self.assertTrue(first["out 1"]["message_id"].startswith("pst:"))
        self.assertEqual(len({v["message_id"] for v in first.values()}), len(first))

    def test_owner_needs_a_clear_sender(self):
        with mock.patch.object(pst, "extract", lambda path, out: None):
            self.assertIsNone(pst.owner(str(self.file), scratch=str(self.scratch)))
        root = pathlib.Path(self.tmp.name) / "tree"
        for rel, raw in mailbox().items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_bytes(raw)
        self.assertEqual(pst.owner_of(pst.messages(root)), ME)

    def test_missing_readpst_is_said_and_leaves_nothing_behind(self):
        with mock.patch("shutil.which", return_value=None), self.assertRaisesRegex(RuntimeError, "pst-utils"):
            list(pst.export(str(self.file), "old.pst", scratch=str(self.scratch)))
        self.assertEqual(list(self.scratch.iterdir()), [])

    @unittest.skipIf(router is None, "router needs psycopg")
    def test_router_knows_the_file(self):
        self.assertEqual(router.classify(self.file), "outlook-pst")
        renamed = self.file.rename(self.file.with_name("upload.bin"))
        self.assertEqual(router.classify(renamed), "outlook-pst")


if __name__ == "__main__":
    unittest.main()
