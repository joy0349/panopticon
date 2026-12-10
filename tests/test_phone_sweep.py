import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

for d in ("importers", "router"):
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", d))
try:
    import run
except ImportError:  # psycopg is only installed on the server
    run = None


class Conn:
    """Remembers what the sweep records as taken."""
    def __init__(self):
        self.taken = set()

    def execute(self, sql, key):
        if sql.startswith("insert"):
            self.taken.add(key)
        return mock.Mock(fetchone=lambda: (1,) if key in self.taken else None)


@unittest.skipIf(run is None, "needs psycopg")
class PhoneSweep(unittest.TestCase):
    def test_unfinished_backups_wait_until_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            phone, inbox = root / "phone", root / "inbox"
            for d in (phone, inbox / "incoming", inbox / "complete"):
                d.mkdir(parents=True)

            def put(name, data):
                (phone / name).write_bytes(data)
                os.utime(phone / name, (1_700_000_000, 1_700_000_000))

            def taken():
                return sorted(p.name.split("__", 1)[1] for p in (inbox / "complete").iterdir()
                              if not p.name.endswith(".upload.json"))

            put("sms-1.xml", b'<smses count="2">\n  <sms body="cut')
            put("calls-1.xml", b'<calls count="1">\n  <call />\n')
            put("notes.xml", b"<x>")
            conn = Conn()
            with mock.patch.object(run, "PHONE", phone), mock.patch.object(run, "INBOX", inbox):
                self.assertEqual(run.phone_sweep(conn), 0)
                self.assertEqual(taken(), ["notes.xml"])
                put("sms-1.xml", b'<smses count="2">\n  <sms body="whole" />\n</smses>\r\n')
                put("calls-1.xml", b'<calls count="1">\n  <call />\n</calls>')
                self.assertEqual(run.phone_sweep(conn), 0)
            self.assertEqual(taken(), ["calls-1.xml", "notes.xml", "sms-1.xml"])


if __name__ == "__main__":
    unittest.main()
