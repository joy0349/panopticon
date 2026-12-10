"""The HTTP routes are part of the public surface (the web app and the device clients call them).

Adding or removing a route changes docs/api-routes.txt; that diff is the review. Refresh it with
    python tests/test_api_surface.py --write
The app is imported in a subprocess because other tests replace `fastapi` with a stub.
"""
import os
import pathlib
import re
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "docs" / "api-routes.txt"

PROBE = """
import sys
sys.path[:0] = [sys.argv[1] + "/api", sys.argv[1] + "/importers", sys.argv[1] + "/router"]
import app
rows = sorted({(r.path, m) for r in app.app.routes for m in (getattr(r, "methods", None) or []) if m not in ("HEAD", "OPTIONS")})
print(chr(10).join(f"{m} {p}" for p, m in rows))
"""


def current_routes() -> str:
    env = dict(os.environ, AUTH_MODE="none", COOKIE_SECURE="0", PYTHONWARNINGS="ignore", PG_DSN="host=127.0.0.1 port=1 dbname=none connect_timeout=1")
    out = subprocess.run([sys.executable, "-c", PROBE, str(ROOT)], capture_output=True, text=True, env=env, timeout=120)
    if out.returncode:
        raise RuntimeError(out.stderr[-2000:])
    # app import may log startup noise (e.g. a failed DB connect) to stdout; keep only "METHOD /path" rows
    rows = [ln for ln in out.stdout.splitlines() if re.fullmatch(r"[A-Z]+ /\S*", ln)]
    return "\n".join(rows) + "\n"


class Surface(unittest.TestCase):
    def test_routes_match_the_snapshot(self):
        expected = SNAPSHOT.read_text(encoding="utf-8").replace("\r\n", "\n")
        self.assertEqual(current_routes(), expected, "routes changed: review, then python tests/test_api_surface.py --write")


CHECK = """
import sys
sys.path[:0] = [sys.argv[1] + "/api", sys.argv[1] + "/importers", sys.argv[1] + "/router"]
import app
from fastapi.testclient import TestClient
c = TestClient(app.app)
h = c.get("/api/auth/login", follow_redirects=False).headers
print(h.get("x-content-type-options"), h.get("referrer-policy"), h.get("x-frame-options"))
print(c.get("/api/auth/logout", follow_redirects=False).status_code)
r = c.post("/api/auth/logout", follow_redirects=False)
print(r.status_code)
print(r.json()["redirect"])
print(c.post("/api/auth/logout", headers={"Origin": "null"}, follow_redirects=False).status_code)
print(c.post("/api/auth/logout", headers={"Origin": "https://evil.test"}, follow_redirects=False).status_code)
"""


class Hardening(unittest.TestCase):
    def test_headers_and_post_only_logout(self):
        env = dict(os.environ, AUTH_MODE="none", COOKIE_SECURE="0", PYTHONWARNINGS="ignore", PG_DSN="host=127.0.0.1 port=1 dbname=none connect_timeout=1")
        out = subprocess.run([sys.executable, "-c", CHECK, str(ROOT)], capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr[-1500:])
        lines = [ln for ln in out.stdout.splitlines() if re.fullmatch(r"\d{3}|/|nosniff .*", ln)]  # the app also logs to stdout
        self.assertEqual(lines, ["nosniff no-referrer SAMEORIGIN", "405", "200", "/", "403", "403"])


if __name__ == "__main__":
    if "--write" in sys.argv:
        SNAPSHOT.write_text(current_routes(), encoding="utf-8", newline="\n")
        print(f"wrote {SNAPSHOT}")
    else:
        unittest.main()
