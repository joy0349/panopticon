#!/usr/bin/env python3
"""Pull a rolling SimpleFIN window into immutable bronze JSON, then flatten it to Parquet.

Env: SIMPLEFIN_ACCESS_URL. Exit 3 if the bridge reported errors (data is still saved).
Never prints the URL, balances or transactions.
"""
import argparse
import base64
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal

import pyarrow as pa
import pyarrow.parquet as pq

UTC = dt.timezone.utc
TS = pa.timestamp("us", tz="UTC")
TXN = pa.schema([
    ("snapshot_at", TS), ("account_id", pa.string()), ("txn_id", pa.string()),
    ("posted_at", TS), ("transacted_at", TS), ("amount", pa.decimal128(18, 2)),
    ("description", pa.string()), ("payee", pa.string()), ("memo", pa.string()),
    ("mcc", pa.string()), ("pending", pa.bool_()),
])
ACCT = pa.schema([
    ("snapshot_at", TS), ("account_id", pa.string()), ("institution", pa.string()),
    ("account_name", pa.string()), ("currency", pa.string()), ("has_holdings", pa.bool_()),
])


def window(days, until, now):
    """Query for transactions from `days` ago, up to `until` days ago (0: up to now)."""
    q = {"start-date": now - days * 86400, "pending": 1}
    if until:
        q["end-date"] = now - until * 86400
    return urllib.parse.urlencode(q)


def fetch(access_url, days, until=0):
    u = urllib.parse.urlsplit(access_url.strip())
    if u.scheme != "https" or not u.username:
        sys.exit("SIMPLEFIN_ACCESS_URL is not an https URL with credentials")
    host = u.hostname + (f":{u.port}" if u.port else "")
    auth = f"{urllib.parse.unquote(u.username)}:{urllib.parse.unquote(u.password or '')}"
    url = f"https://{host}{u.path.rstrip('/')}/accounts?{window(days, until, int(time.time()))}"
    req = urllib.request.Request(url, headers={
        "Authorization": "Basic " + base64.b64encode(auth.encode()).decode(),
        "User-Agent": "panopticon-pipeline"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        sys.exit(f"SimpleFIN returned HTTP {e.code}")
    except urllib.error.URLError as e:
        sys.exit(f"SimpleFIN unreachable: {type(e.reason).__name__}")


def stamp_of(value):
    return dt.datetime.fromtimestamp(int(value), UTC) if value else None   # 0 means "not yet"


def flatten(doc, snapshot_at):
    accounts, txns = [], []
    for a in doc.get("accounts", []):
        org = a.get("org") or {}
        accounts.append(dict(
            snapshot_at=snapshot_at, account_id=a["id"],
            institution=org.get("name") or org.get("domain"), account_name=a.get("name"),
            currency=a.get("currency"), has_holdings=bool(a.get("holdings"))))
        for t in a.get("transactions") or []:
            posted = stamp_of(t.get("posted"))
            txns.append(dict(
                snapshot_at=snapshot_at, account_id=a["id"], txn_id=str(t["id"]),
                posted_at=posted, transacted_at=stamp_of(t.get("transacted_at")),
                amount=Decimal(str(t["amount"])).quantize(Decimal("0.01")),
                description=t.get("description"), payee=t.get("payee"), memo=t.get("memo"),
                mcc=str(t["mcc"]) if t.get("mcc") else None,
                pending=bool(t.get("pending")) or posted is None))
    return accounts, txns


def write(path, data):
    with open(path + ".tmp", "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(path + ".tmp", 0o440)
    os.replace(path + ".tmp", path)


def write_table(path, rows, schema):
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), path + ".tmp", compression="zstd")
    os.chmod(path + ".tmp", 0o440)
    os.replace(path + ".tmp", path)


def store(raw, root, snapshot_at):
    doc = json.loads(raw)
    name = snapshot_at.strftime("%Y%m%dT%H%M%S%fZ")
    parsed = os.path.join(root, "parsed")
    os.makedirs(parsed, mode=0o750, exist_ok=True)
    write(os.path.join(root, f"snapshot-{name}.json"), raw)      # raw first: it is the record
    accounts, txns = flatten(doc, snapshot_at)
    write_table(os.path.join(parsed, f"txns-{name}.parquet"), txns, TXN)
    write_table(os.path.join(parsed, f"accounts-{name}.parquet"), accounts, ACCT)
    return accounts, txns, doc.get("errors") or doc.get("errlist") or []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--until", type=int, default=0, help="stop this many days ago: for fetching older windows")
    ap.add_argument("--root", default="/srv/personal-data/bronze/simplefin")
    args = ap.parse_args()
    raw = fetch(os.environ.get("SIMPLEFIN_ACCESS_URL", ""), args.days, args.until)
    accounts, txns, errors = store(raw, args.root, dt.datetime.now(UTC))
    print(f"saved snapshot: {len(accounts)} accounts, {len(txns)} transactions, {len(errors)} errors")
    for e in errors[:10]:
        print("  bridge error:", str(e.get("msg") if isinstance(e, dict) else e)[:200])
    return 3 if errors or not accounts else 0


if __name__ == "__main__":
    sys.exit(main())
