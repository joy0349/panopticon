import os
import pathlib
import sys
import tempfile
import unittest

for d in ("importers", "router"):
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", d))
try:
    import run
except ImportError:  # psycopg is only installed on the server
    run = None


@unittest.skipIf(run is None, "needs psycopg")
class HandOver(unittest.TestCase):
    def test_copies_whole_files_under_safe_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp)
            (home / "consume").mkdir()
            (home / "incoming").mkdir()
            source = home / "x"
            source.write_bytes(b"%PDF-1.4")
            for name in ("../.hidden/tax.pdf", "../.hidden/tax.pdf", "..."):
                self.assertEqual(run.to_paperless(str(source), name, home), "sent to Paperless")
            names = sorted(p.name for p in (home / "consume").iterdir())
            self.assertEqual(len(names), 3)
            self.assertTrue(all(n.endswith(".pdf") and not n.startswith(".") for n in names))
            self.assertEqual(list((home / "incoming").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
