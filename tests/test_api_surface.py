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


if __name__ == "__main__":
    if "--write" in sys.argv:
        SNAPSHOT.write_text(current_routes(), encoding="utf-8", newline="\n")
        print(f"wrote {SNAPSHOT}")
    else:
        unittest.main()
