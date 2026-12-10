"""Run: python3 test_parse_linkedin.py (needs pyarrow)."""
import datetime as dt, glob, os, subprocess, sys, tempfile, zipfile
import pyarrow.parquet as pq

CONNECTIONS = ('Notes:\n"When exporting your connection data, you may notice that some of the email addresses are missing."\n\n'
               'First Name,Last Name,URL,Email Address,Company,Position,Connected On\n'
               'Ann,Lee,https://www.linkedin.com/in/Ann-Lee-123/,Ann@Example.test,"Acme, Inc",Engineer,05 Mar 2021\n'
               'Bo,,https://www.linkedin.com/in/bo,,,,garbage\n')
MESSAGES = ('CONVERSATION ID,CONVERSATION TITLE,FROM,SENDER PROFILE URL,TO,RECIPIENT PROFILE URLS,DATE,SUBJECT,CONTENT,FOLDER,ATTACHMENTS\n'
            'c1,,Me,https://www.linkedin.com/in/me,Ann Lee,https://www.linkedin.com/in/ann-lee-123,2023-05-01 12:34:56 UTC,,"hi,\nthere",INBOX,\n')
POSITIONS = 'Company Name,Title,Description,Location,Started On,Finished On\nAcme,Eng,,Remote,Mar 2019,\n'
EXTRA = 'a,b,c\n1,2,3\n'

with tempfile.TemporaryDirectory() as tmp:
    zp, root = os.path.join(tmp, "export.zip"), os.path.join(tmp, "out")
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("Connections.csv", "﻿" + CONNECTIONS)
        z.writestr("messages.csv", MESSAGES)
        z.writestr("sub/Positions.csv", POSITIONS)
        z.writestr("Ads Clicked.csv", EXTRA)
    run = lambda: subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "parse_linkedin.py"), zp, root],
                                 check=True, capture_output=True, text=True).stdout
    first = run()
    assert "connections=2" in first and "messages=1" in first and "positions=1" in first and "ads clicked.csv" in first, first
    assert "nothing new" in run(), "second run must be a no-op"
    read = lambda t: pq.read_table(glob.glob(os.path.join(root, "parsed", t, "*.parquet"))[0]).to_pylist()
    a, b = read("connections")
    assert (a["handle"], a["email"], a["company"], a["connected_on"]) == ("ann-lee-123", "ann@example.test", "Acme, Inc", dt.date(2021, 3, 5)), a
    assert b["connected_on"] is None and b["email"] is None and b["last_name"] is None, b
    m, = read("messages")
    assert m["to_handles"] == ["ann-lee-123"] and m["content"] == "hi,\nthere" and m["sent_at"].isoformat().startswith("2023-05-01T12:34:56"), m
    p, = read("positions")
    assert p["started_on"] == dt.date(2019, 3, 1) and p["finished_on"] is None, p
print("ok")
