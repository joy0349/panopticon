#!/usr/bin/env python3
"""Maintain the identity crosswalk on encrypted storage.

Adds people and identifiers from Immich named faces and, optionally, a vCard export.
Only appends: rows you edited are never changed or removed. Prints counts only.
"""
import argparse
import csv
import os
import re
import shutil
import sys
import unicodedata

PEOPLE = ["person_id", "display_name", "category", "notes"]
IDS = ["person_id", "source", "identifier_type", "identifier_value"]


def norm_name(name):
    return " ".join(unicodedata.normalize("NFKC", name or "").casefold().split())


def norm_phone(value):
    digits = re.sub(r"\D", "", value)
    if value.strip().startswith("+"):
        return "+" + digits if 8 <= len(digits) <= 15 else None
    if len(digits) == 10:                      # assume a North American number
        return "+1" + digits
    if len(digits) == 11 and digits.startswith("1"):
        return "+" + digits
    return None


def parse_vcard(text):
    text = re.sub(r"\r?\n[ \t]", "", text)     # unfold continuation lines
    card = None
    for line in text.splitlines():
        if line.upper() == "BEGIN:VCARD":
            card = {"name": None, "ids": []}
        elif line.upper() == "END:VCARD":
            if card and card["name"] and card["ids"]:
                yield card
            card = None
        elif card is not None and ":" in line:
            key, value = line.split(":", 1)
            key = key.split(";")[0].split(".")[-1].upper()
            value = value.replace(chr(92) + ",", ",").replace(chr(92) + ";", ";").strip()
            if key == "FN":
                card["name"] = value
            elif key == "EMAIL" and "@" in value:
                card["ids"].append(("email", value.lower()))
            elif key == "TEL":
                phone = norm_phone(value.removeprefix("tel:"))
                if phone:
                    card["ids"].append(("phone", phone))


def read(path):
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def write(path, fields, rows):
    if os.path.exists(path):
        shutil.copyfile(path, path + ".bak")
    with open(path + ".tmp", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    os.chmod(path + ".tmp", 0o644)             # the directory limits who gets in
    os.replace(path + ".tmp", path)


def merge(people, ids, incoming, source):
    """incoming: iterable of {name, ids:[(type, value)]}. Returns (new people, new ids, skipped)."""
    by_name = {norm_name(p["display_name"]): p["person_id"] for p in people}
    owner = {(i["identifier_type"], i["identifier_value"].lower()): i["person_id"] for i in ids}
    highest = max((int(m.group(1)) for p in people if (m := re.fullmatch(r"p(\d+)", p["person_id"]))), default=0)
    added_people = added_ids = skipped = 0
    for entry in incoming:
        known = next((owner[(t, v.lower())] for t, v in entry["ids"] if (t, v.lower()) in owner), None)
        pid = known or by_name.get(norm_name(entry["name"]))
        if not pid:
            highest += 1
            pid = f"p{highest:04d}"
            people.append({"person_id": pid, "display_name": entry["name"].strip(), "category": "", "notes": ""})
            by_name[norm_name(entry["name"])] = pid
            added_people += 1
        for kind, value in entry["ids"]:
            key = (kind, value.lower())
            if key not in owner:
                owner[key] = pid
                ids.append({"person_id": pid, "source": source, "identifier_type": kind, "identifier_value": value})
                added_ids += 1
            elif owner[key] != pid:
                skipped += 1                   # already belongs to someone else: leave it
    return added_people, added_ids, skipped


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="/srv/personal-data/config/identity")
    ap.add_argument("--vcard")
    ap.add_argument("--immich", default="/srv/local/silver/immich_people.parquet")
    ap.add_argument("--linkedin", default="/srv/local/silver/linkedin_connections.parquet")
    args = ap.parse_args()
    people_path = os.path.join(args.dir, "dim_people.csv")
    ids_path = os.path.join(args.dir, "person_identifiers.csv")
    people, ids = read(people_path), read(ids_path)
    if args.immich and os.path.exists(args.immich):
        import pyarrow.parquet as pq
        rows = pq.read_table(args.immich).to_pylist()
        faces = [{"name": r["immich_name"], "ids": [("immich_person_uuid", r["immich_person_uuid"])]}
                 for r in rows if r["immich_name"] and not r["is_hidden"]]
        print("immich: +%d people, +%d identifiers, %d conflicts" % merge(people, ids, faces, "immich"))
    if args.linkedin and os.path.exists(args.linkedin):
        import pyarrow.parquet as pq
        conns = [{"name": r["display_name"],
                  "ids": [("linkedin_handle", r["handle"])] + ([("email", r["email"])] if r["email"] else [])}
                 for r in pq.read_table(args.linkedin).to_pylist() if r["display_name"] and r["handle"]]
        print("linkedin: +%d people, +%d identifiers, %d conflicts" % merge(people, ids, conns, "linkedin"))
    if args.vcard:
        with open(args.vcard, encoding="utf-8", errors="replace") as fh:
            cards = list(parse_vcard(fh.read()))
        # only contacts that already exist, or that carry an email or phone, are added
        print("vcard: %d contacts; +%%d people, +%%d identifiers, %%d conflicts" % len(cards)
              % merge(people, ids, cards, "vcard"))
    write(people_path, PEOPLE, people)
    write(ids_path, IDS, ids)
    print(f"crosswalk now: {len(people)} people, {len(ids)} identifiers")


if __name__ == "__main__":
    sys.exit(main())
