"""Run: python3 test_identity.py"""
import os, subprocess, sys, tempfile
import identity

CARD = ("BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Ann  Lee\r\nitem1.EMAIL;TYPE=HOME:Ann@Example.test\r\n"
        "TEL;TYPE=CELL:(555) 555-0100\r\nEND:VCARD\r\nBEGIN:VCARD\r\nFN:No Contact\r\nEND:VCARD\r\n"
        "BEGIN:VCARD\r\nFN:Bo\r\nEMAIL:bo@exa\r\n mple.test\r\nEND:VCARD\r\n")
cards = list(identity.parse_vcard(CARD))
assert [c["name"] for c in cards] == ["Ann  Lee", "Bo"]
assert cards[0]["ids"] == [("email", "ann@example.test"), ("phone", "+15555550100")]
assert cards[1]["ids"] == [("email", "bo@example.test")]
with tempfile.TemporaryDirectory() as d:
    vcf = os.path.join(d, "c.vcf"); open(vcf, "w", newline="").write(CARD)
    identity.write(os.path.join(d, "dim_people.csv"), identity.PEOPLE,
                   [{"person_id": "p0007", "display_name": "ann lee", "category": "friend", "notes": "mine"}])
    run = lambda: subprocess.run([sys.executable, identity.__file__, "--dir", d, "--vcard", vcf, "--immich", ""],
                                 check=True, capture_output=True, text=True).stdout
    assert "+1 people, +3 identifiers" in run()
    assert "+0 people, +0 identifiers" in run()
    people = identity.read(os.path.join(d, "dim_people.csv"))
    assert [(p["person_id"], p["category"]) for p in people] == [("p0007", "friend"), ("p0008", "")]
    import pyarrow as pa, pyarrow.parquet as pq
    li = os.path.join(d, "li.parquet")
    pq.write_table(pa.Table.from_pylist([
        {"display_name": "Ann Lee", "handle": "ann-lee-123", "email": "ann@example.test"},   # existing person + email
        {"display_name": "Cy Poe", "handle": "cy-poe", "email": None}]), li)
    out = subprocess.run([sys.executable, identity.__file__, "--dir", d, "--linkedin", li, "--immich", ""],
                         check=True, capture_output=True, text=True).stdout
    assert "linkedin: +1 people, +2 identifiers, 0 conflicts" in out, out
    ids = identity.read(os.path.join(d, "person_identifiers.csv"))
    assert ("p0007", "linkedin_handle", "ann-lee-123") in [(i["person_id"], i["identifier_type"], i["identifier_value"]) for i in ids]
print("ok")
