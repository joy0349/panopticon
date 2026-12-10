import pathlib
import sys
import time
import unittest
from unittest import mock

root = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "api")]

import localauth  # noqa: E402


class Passwords(unittest.TestCase):
    def test_round_trip_and_wrong_password(self):
        stored = localauth.hash_password("correct horse battery")
        self.assertTrue(stored.startswith("scrypt$"))
        self.assertTrue(localauth.verify_password("correct horse battery", stored))
        self.assertFalse(localauth.verify_password("correct horse batterz", stored))
        self.assertFalse(localauth.verify_password("", stored))

    def test_each_hash_has_its_own_salt(self):
        self.assertNotEqual(localauth.hash_password("same password!"), localauth.hash_password("same password!"))

    def test_missing_or_malformed_hash_never_passes(self):
        for stored in (None, "", "plain", "scrypt$1$2$3$4", "md5$1$2$3$4$5", "scrypt$99999999999$8$1$AA==$AA==",
                       "scrypt$32768$8$1$!!!$!!!"):
            self.assertFalse(localauth.verify_password("anything at all", stored), stored)

    def test_unicode_password(self):
        stored = localauth.hash_password("pässwörd-日本語-ok")
        self.assertTrue(localauth.verify_password("pässwörd-日本語-ok", stored))


class Throttling(unittest.TestCase):
    def test_locks_after_the_limit_and_clears_on_success(self):
        t = localauth.Throttle(limit=3, window=300, lock=60)
        for _ in range(3):
            self.assertEqual(t.wait("a"), 0)
            t.failed("a")
        self.assertGreater(t.wait("a"), 0)
        self.assertEqual(t.wait("b"), 0)
        t.ok("a")
        self.assertEqual(t.wait("a"), 0)

    def test_lock_expires(self):
        t = localauth.Throttle(limit=1, window=300, lock=60)
        t.failed("a")
        self.assertGreater(t.wait("a"), 0)
        with mock.patch.object(localauth.time, "time", return_value=time.time() + 61):
            self.assertEqual(t.wait("a"), 0)


class Page(unittest.TestCase):
    def test_values_are_escaped(self):
        page = localauth.login_page('/x?"><script>', 'tok"en', '<b>bad</b>')
        self.assertNotIn("<script>", page)
        self.assertNotIn("<b>bad</b>", page)
        self.assertIn('name="csrf"', page)
        self.assertIn('action="/api/auth/login"', page)


class ClientAddress(unittest.TestCase):
    def test_a_forwarded_for_header_cannot_choose_the_address(self):
        from types import SimpleNamespace as NS
        req = NS(client=NS(host="203.0.113.7"), headers={"X-Forwarded-For": "198.51.100.1"})
        self.assertEqual(localauth.client_address(req), "203.0.113.7")
        self.assertEqual(localauth.client_address(NS(client=None, headers={})), "?")


if __name__ == "__main__":
    unittest.main()
