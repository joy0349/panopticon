"""Run: python3 test_pull.py (needs pyarrow)."""
import datetime as dt, glob, json, os, tempfile
from decimal import Decimal
import pyarrow.parquet as pq
import pull

doc = {"errors": [], "accounts": [
    {"id": "A", "name": "Checking", "currency": "USD", "org": {"name": "Bank"}, "holdings": [],
     "transactions": [
         {"id": "1", "posted": 1796000000, "amount": "-12.5", "description": "x", "mcc": 5812},
         {"id": "2", "posted": 0, "transacted_at": 1796000100, "amount": "3", "pending": True}]},
    {"id": "B", "name": "Invest", "currency": "USD", "org": {"domain": "b.test"}, "holdings": [{}]}]}

with tempfile.TemporaryDirectory() as root:
    raw = json.dumps(doc).encode()
    accounts, txns, errors = pull.store(raw, root, dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc))
    assert open(glob.glob(os.path.join(root, "snapshot-*.json"))[0], "rb").read() == raw
    t = pq.read_table(glob.glob(os.path.join(root, "parsed", "txns-*.parquet"))[0]).to_pylist()
    assert (t[0]["amount"], t[0]["mcc"], t[0]["pending"]) == (Decimal("-12.50"), "5812", False), t[0]
    assert t[1]["posted_at"] is None and t[1]["pending"] and t[1]["transacted_at"]
    assert [a["has_holdings"] for a in accounts] == [False, True] and accounts[1]["institution"] == "b.test"
    for f in glob.glob(os.path.join(root, "**", "*.*"), recursive=True):
        os.chmod(f, 0o600)
assert pull.window(30, 0, 8640000) == "start-date=6048000&pending=1"
assert pull.window(30, 10, 8640000) == "start-date=6048000&pending=1&end-date=7776000"
print("ok")
