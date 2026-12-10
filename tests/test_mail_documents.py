import datetime as dt
import pathlib
import sys
import unittest
from email.message import EmailMessage

root = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "api"), str(root / "importers")]

import mail_documents as m  # noqa: E402
import maildocs  # noqa: E402


def mail(*files):
    msg = EmailMessage()
    msg["From"], msg["Date"], msg["Message-ID"] = "a@example.test", "Sat, 05 Dec 2026 12:00:00 +0000", "<one@example.test>"
    msg.set_content("see attached")
    for name, kind, data in files:
        major, minor = kind.split("/")
        msg.add_attachment(data, maintype=major, subtype=minor, filename=name)
    return msg.as_bytes()


class Extract(unittest.TestCase):
    def test_documents_only(self):
        raw = mail(("Lease.PDF", "application/pdf", b"%PDF-1"), ("logo.png", "image/png", b"png"),
                   ("plan.docx", "application/octet-stream", b"zip"), ("meet.ics", "text/calendar", b"x"),
                   ("statement", "application/pdf", b"%PDF-2"))
        self.assertEqual([(n, e) for n, e, _ in m.documents(raw)],
                         [("Lease.PDF", "pdf"), ("plan.docx", "docx"), ("statement.pdf", "pdf")])
        self.assertEqual(list(m.documents(mail())), [])
        self.assertEqual(m.message_id(raw), "one@example.test")


class Send(unittest.TestCase):
    def test_outcome(self):
        self.assertIsNone(maildocs.outcome(None))
        self.assertIsNone(maildocs.outcome({"status": "started"}))
        self.assertEqual(maildocs.outcome({"status": "success", "result_data": {"document_id": 7}}), ("added", 7, ""))
        self.assertEqual(maildocs.outcome({"status": "success", "result_data": {"duplicate_of": 3}})[:2], ("duplicate", 3))
        self.assertEqual(maildocs.outcome({"status": "failure", "result_data": {"error_message": "bad file"}}), ("failed", None, "bad file"))

    def test_words(self):
        self.assertEqual(maildocs.title("Lease_2026 final.pdf"), "Lease 2026 final")
        row = {"account": "", "source": "proton", "sent_at": dt.datetime(2026, 12, 5, 3, tzinfo=dt.timezone.utc),
               "from_addr": None, "subject": "Hi", "name": "a.pdf"}
        self.assertIn("(Proton), 2026-12-04", maildocs.note(row, dt.timezone(dt.timedelta(hours=-5))))


if __name__ == "__main__":
    unittest.main()
