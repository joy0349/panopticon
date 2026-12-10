"""Regressions for the code-scanning findings: open redirect, upload path handling, and quadratic regexes.

The app is imported in a subprocess because other tests replace `fastapi` with a stub.
"""
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "api"), str(ROOT / "importers")]

import money  # noqa: E402
import phone  # noqa: E402

PROBE = """
import sys, tempfile, pathlib
sys.path[:0] = [sys.argv[1] + "/api", sys.argv[1] + "/importers", sys.argv[1] + "/router"]
import app
from fastapi import HTTPException
bad = []
for value in ("//evil.example", "/\\\\evil.example", "/\\t/evil.example", "/\\n/evil.example", "http://evil.example", "evil", "", None,
              "/ok\\x00", "javascript:alert(1)"):
    if app.safe_next(value) != "/":
        bad.append(("redirect", value))
for value in ("/", "/timeline", "/map?x=1#top"):
    if app.safe_next(value) != value:
        bad.append(("kept", value))
for value in ("a" * 32 + "\\n", "../" + "a" * 29, "A" * 32, "a" * 31, "a" * 33, "", "a" * 32 + "/x"):
    try:
        app._paths(value)
        bad.append(("id accepted", value))
    except HTTPException:
        pass
part, info = app._paths("0123456789abcdef0123456789abcdef")
if part.name != "0123456789abcdef0123456789abcdef.part" or info.suffix != ".json":
    bad.append(("paths", part, info))
base = pathlib.Path(tempfile.mkdtemp())
for name in ("../x", "..", "a/../../x", "/etc/passwd"):
    try:
        app._inside(base, name)
        bad.append(("inside accepted", name))
    except HTTPException:
        pass
if app._inside(base, "ok.bin").parent != pathlib.Path(__import__("os").path.realpath(base)):
    bad.append(("inside parent",))
print("BAD" if bad else "OK", bad)
"""


class AppHelpers(unittest.TestCase):
    def test_redirect_and_upload_paths(self):
        env = dict(os.environ, AUTH_MODE="none", COOKIE_SECURE="0", PYTHONWARNINGS="ignore",
                   PG_DSN="host=127.0.0.1 port=1 dbname=none connect_timeout=1")
        out = subprocess.run([sys.executable, "-c", PROBE, str(ROOT)], capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr[-1500:])
        self.assertEqual(out.stdout.strip().splitlines()[-1], "OK []", out.stdout)  # the app may log a warning first


class LinearTime(unittest.TestCase):
    def test_long_links_are_not_quadratic(self):
        text = "https://example.com/" + "a" * 60000
        start = time.perf_counter()
        phone.redact("com.x", "t", text)
        self.assertLess(time.perf_counter() - start, 1.0)

    def test_links_with_a_keyword_are_still_hidden(self):
        self.assertEqual(phone.redact("com.x", "t", "go https://a.b/Reset?x=1 now")[1], "go [link hidden] now")
        self.assertEqual(phone.redact("com.x", "t", "see https://a.b/photos now")[1], "see https://a.b/photos now")

    def test_long_payees_are_not_quadratic(self):
        start = time.perf_counter()
        money.payee_key("x" * 60000)
        money.payee_key(None, "y" * 60000 + "1")
        self.assertLess(time.perf_counter() - start, 1.0)

    def test_payee_key_unchanged(self):
        self.assertEqual(money.payee_key("TRADER JOE'S #552 11/03"), "trader joe's")
        self.assertEqual(money.payee_key(None, "SQ *Blue Cafe 8842"), "sq blue cafe")


if __name__ == "__main__":
    unittest.main()
