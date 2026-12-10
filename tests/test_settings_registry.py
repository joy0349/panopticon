"""The settings registry (deploy/settings.py) must match what the code reads, in both directions."""
import collections
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "deploy"))
import settings  # noqa: E402

READS = [
    (r'os\.environ\.get\(\s*["\']([A-Z][A-Z0-9_]+)["\']', "py"),
    (r'os\.environ\[\s*["\']([A-Z][A-Z0-9_]+)["\']', "py"),
    (r'os\.getenv\(\s*["\']([A-Z][A-Z0-9_]+)["\']', "py"),
    (r'\{\$([A-Z][A-Z0-9_]+)[:}]', "caddy"),
    (r'import\.meta\.env\.([A-Z][A-Z0-9_]+)', "vite"),
    (r'env_var\(\s*[\'"]([A-Z][A-Z0-9_]+)', "dbt"),
    (r'\$\{([A-Z][A-Z0-9_]+)(?::[-?+=][^}]*)?\}', "sh"),
]
# read by code but not configuration: locals of a script, or values a tool is handed on its command line
INTERNAL = {"DB", "PORTAL_USER", "PYTHONWARNINGS", "TZ", "PANOPTICON_BIN", "PANOPTICON_LOCK", "PANOPTICON_STATUS", "MIG_ROOT", "MIG_SRC", "MIG_SYSTEMCTL"}
SKIP_PREFIX = ("tests/", "web/package-lock", "LICENSE", "CHANGELOG", "README", "ARCHITECTURE", "AGENTS", "docs/", "ci/")


def tracked_files():
    try:
        out = subprocess.check_output(["git", "ls-files"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL)
        return [f for f in out.split("\n") if f]
    except (OSError, subprocess.CalledProcessError):
        return [str(p.relative_to(ROOT)).replace("\\", "/") for p in ROOT.rglob("*")
                if p.is_file() and ".git" not in p.parts and "node_modules" not in p.parts]


def used_names():
    found = collections.defaultdict(set)
    for f in tracked_files():
        if f.startswith(SKIP_PREFIX) or f.endswith((".png", ".jpg", ".apk", ".kt", ".svg", ".lock", ".example")):
            continue
        p = ROOT / f
        try:
            text = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for rx, kind in READS:
            if kind == "sh" and not (text.startswith("#!") or p.suffix in (".sh", ".yml", ".service")):
                continue
            for m in re.finditer(rx, text):
                found[m.group(1)].add(f)
    return found


class Registry(unittest.TestCase):
    def test_every_setting_the_code_reads_is_registered(self):
        missing = {n: sorted(fs)[:2] for n, fs in used_names().items()
                   if n not in settings.BY_NAME and n not in INTERNAL}
        self.assertEqual(missing, {}, "add these to deploy/settings.py (with a default and a description)")

    def test_every_registered_setting_is_used_somewhere(self):
        texts = []
        for f in tracked_files():
            if f.startswith(("deploy/settings.py", ".env.example", "tests/", "docs/")) or f.endswith((".png", ".apk", ".lock")):
                continue
            try:
                texts.append((ROOT / f).read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError):
                pass
        blob = "\n".join(texts)
        # secrets are read by name through helpers (pull.secret("X")), the others by environment reads
        unused = [s.name for s in settings.REGISTRY if s.name not in blob]
        self.assertEqual(unused, [], "registered but never referenced: remove from deploy/settings.py")

    def test_env_example_is_generated_from_the_registry(self):
        current = (ROOT / ".env.example").read_text(encoding="utf-8").replace("\r\n", "\n")
        self.assertEqual(current, settings.example().replace("\r\n", "\n"),
                         "run: python deploy/settings.py example > .env.example")

    def test_names_are_unique(self):
        names = [s.name for s in settings.REGISTRY]
        self.assertEqual(len(names), len(set(names)))


class Check(unittest.TestCase):
    def run_check(self, files):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            for name, body in files.items():
                p = root / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(body, encoding="utf-8")
            return settings.check(root)

    def test_clean_local_setup(self):
        problems = self.run_check({"site.env": "AUTH_MODE=local\nDEFAULT_TZ=UTC\n",
                                   "panopticon.env": "SESSION_SECRET=abc\nASK_PG_DSN=dbname=x\n"})
        self.assertEqual([p for p in problems if p[0] == "error"], [])

    def test_trailing_comment_unknown_key_and_missing_secret(self):
        problems = self.run_check({"site.env": "AUTH_MODE=oidc\nLLM_MODEL=m   # a note\nNOPE=1\n", "panopticon.env": ""})
        text = " | ".join(m for _, m in problems)
        self.assertIn("trailing # comment", text)
        self.assertIn("unknown setting NOPE", text)
        self.assertIn("missing required setting OIDC_ISSUER", text)

    def test_secret_in_site_env_is_an_error(self):
        problems = self.run_check({"site.env": "AUTH_MODE=none\nSESSION_SECRET=abc\n", "panopticon.env": "ASK_PG_DSN=x\n"})
        self.assertTrue(any(l == "error" and "belongs in" in m for l, m in problems))

    def test_blank_number_is_an_error_except_upload_cap(self):
        problems = self.run_check({"site.env": "AUTH_MODE=none\nSESSION_HOURS=\nMAX_UPLOAD_BYTES=\n", "panopticon.env": "ASK_PG_DSN=x\n"})
        msgs = " | ".join(m for l, m in problems if l == "error")
        self.assertIn("SESSION_HOURS", msgs)
        self.assertNotIn("MAX_UPLOAD_BYTES", msgs)


if __name__ == "__main__":
    unittest.main()
