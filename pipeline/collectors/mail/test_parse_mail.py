"""Run: python3 test_parse_mail.py (needs pyarrow)."""
import glob, os, tempfile, subprocess, sys
import pyarrow.parquet as pq

SAMPLE = (b"Message-ID: <b@x>\r\nReferences: <a@x> <z@x>\r\nIn-Reply-To: <z@x>\r\n"
          b"From: Ann <Ann@Example.test>\r\nTo: me@example.test\r\nSubject: =?utf-8?q?caf=C3=A9?=\r\n"
          b"Date: Tue, 01 Dec 2026 23:30:00 -0500\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n"
          b"hello\r\n> quoted\r\n-- \r\nsignature\r\n")
HTML = b"From: a@b.test\r\nDate: garbage\r\nContent-Type: text/html\r\n\r\n<style>x{}</style><p>Hi <b>you</b></p>"

with tempfile.TemporaryDirectory() as root:
    d = os.path.join(root, "maildir", "All Mail", "new")
    os.makedirs(d)
    open(os.path.join(d, "1"), "wb").write(SAMPLE)
    open(os.path.join(d, "2"), "wb").write(HTML)
    run = lambda: subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "parse_mail.py"), root],
                                 check=True, capture_output=True, text=True).stdout
    assert "parsed 2 " in run() and "parsed 0 " in run()
    rows = sorted(pq.read_table(glob.glob(os.path.join(root, "parsed", "*.parquet"))[0]).to_pylist(), key=lambda r: r["file_key"])
    a, b = rows
    assert (a["thread_id"], a["from_addr"], a["subject"], a["body_text"]) == ("a@x", "ann@example.test", "café", "hello"), a
    assert a["sent_at"].isoformat().startswith("2026-12-02T04:30") and not a["sent_at_is_arrival"]
    assert b["body_text"] == "Hi you" and b["sent_at_is_arrival"] and b["message_id"].startswith("sha256:"), b
print("ok")
