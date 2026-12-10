import pathlib
import sys
import unittest

sys.path[:0] = [str(pathlib.Path(__file__).resolve().parents[1] / "api")]

import mailbox as m  # noqa: E402

ACCOUNTS = ["first@gmail.com", "second@gmail.com"]


class Mailbox(unittest.TestCase):
    def test_by_address(self):
        self.assertEqual(m.of({"to_addrs": ["A <Second@Gmail.com>"]}, ACCOUNTS), "second@gmail.com")
        self.assertEqual(m.of({"from_addr": "first@gmail.com", "to_addrs": ["x@y.z"]}, ACCOUNTS), "first@gmail.com")
        self.assertEqual(m.of({"to_addrs": ["me@proton.me"]}, ACCOUNTS), "proton")

    def test_an_export_knows_its_account(self):
        got, = m.label([{"account": "second@gmail.com", "to_addrs": ["first@gmail.com"], "subject": "s"}], ACCOUNTS)
        self.assertEqual(got, {"subject": "s", "mailbox": "second@gmail.com"})


if __name__ == "__main__":
    unittest.main()
