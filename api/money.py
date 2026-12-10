"""Spending: bank transactions by category, the person's own corrections, and receipts read from
email (importers/receipts.py) beside the payments they belong to.

A category comes from, in order: what the person set here, then the analytics build (their override
file, merchant code, generic payee rules). What the local model proposes is only a proposal."""
import datetime as dt
import re

CATEGORIES = ("groceries", "dining", "transport", "travel", "shopping", "media & subscriptions", "utilities",
              "housing", "insurance", "education", "health & fitness", "fees & interest", "cash",
              "payments to people & wallets", "other", "not spending")
UNKNOWN = "uncategorized"
NOT_SPENDING = "not spending"  # a card payment or a move between own accounts the bank feed did not pair
NEAR_DAYS = 3
SHIPPED_DAYS = 10  # a charge this long after the receipt still counts when the names agree
REFUND_DAYS = 60  # money back this long after a purchase can still be its refund
LATE_DAYS = 4     # a charge can reach the bank feed this long after its date (seen 2026-12)
LEDGER = ("select txn_key, account_id, timestamp_utc, local_date, amount::double as amount, payee, description, institution, "
          "category, category_source, is_transfer, is_investment from transactions_categorized")


def payee_key(payee: str | None, description: str | None = None) -> str:
    """One name per payee: store numbers, card references and dates left out."""
    text = (payee or description or "").lower()
    text = " ".join(word for word in text.split() if not any(c.isdigit() for c in word))  # no regex: "\S*\d\S*" is quadratic
    return " ".join(re.sub(r"[^a-z&' .-]", " ", text).split())[:80]


def categorised(txns: list[dict], rules: dict) -> list[dict]:
    """`rules`: {payee key: (category, 'you' | 'model')}."""
    out = []
    for t in txns:
        key = payee_key(t.get("payee"), t.get("description"))
        category, why = rules.get(key, (None, None))
        built = t.get("category") or UNKNOWN
        if why == "you":
            built, source = category, "you"
        else:
            source = t.get("category_source") or "none"
        out.append({**t, "key": key, "category": built, "category_source": source,
                    "suggested": category if why == "model" and built == UNKNOWN else None})
    return out


def refunded(txns: list[dict]) -> set:
    """Keys of purchases that were paid back: money into the same account from the same payee, of the
    same amount, no earlier than the purchase. Each refund takes back one purchase, the latest first."""
    bought: dict = {}
    for t in sorted(txns, key=lambda t: (t["local_date"], t["txn_key"])):
        if t["amount"] < 0 and not t.get("is_transfer"):
            what = (t.get("account_id"), payee_key(t.get("payee"), t.get("description")), round(-float(t["amount"]), 2))
            bought.setdefault(what, []).append(t)
    out: set = set()
    for t in sorted(txns, key=lambda t: (t["local_date"], t["txn_key"])):
        if t["amount"] > 0 and not t.get("is_transfer"):
            what = (t.get("account_id"), payee_key(t.get("payee"), t.get("description")), round(float(t["amount"]), 2))
            for p in reversed(bought.get(what, [])):
                if p["txn_key"] not in out and 0 <= (t["local_date"] - p["local_date"]).days <= REFUND_DAYS:
                    out.add(p["txn_key"])
                    break
    return out


def marked(txns: list[dict], rules: dict) -> list[dict]:
    """Categorised, each saying whether it was refunded and whether it counts as spending. Every page
    that totals spending uses this, so that they agree."""
    back = refunded(txns)
    out = categorised(txns, rules)
    for t in out:
        t["refunded"] = t["txn_key"] in back
        t["spending"] = bool(t["amount"] < 0 and not t.get("is_transfer") and not t.get("is_investment")
                             and t["category"] != NOT_SPENDING and not t["refunded"])
    return out


def covered_through(pulled: dt.datetime | None, zone) -> dt.date | None:
    """The last day whose charges should all have arrived by the latest pull (UTC, without a zone, as
    the analytics tables keep it). A later day without a purchase is unknown, not 0."""
    if pulled is None:
        return None
    return pulled.replace(tzinfo=dt.timezone.utc).astimezone(zone).date() - dt.timedelta(days=LATE_DAYS + 1)


def first_month(today: dt.date, months: int) -> dt.date:
    """The first day of the span of `months` calendar months that ends with this one."""
    year, month = divmod(today.year * 12 + today.month - months, 12)
    return dt.date(year, month + 1, 1)


def words(text: str | None) -> set:
    return {w for w in re.findall(r"[a-z]{3,}", (text or "").lower())} - {"the", "inc", "llc", "com", "www"}


def match(receipts: list[dict], txns: list[dict]) -> dict:
    """{receipt id: txn_key}: the same amount (within 1%) within a few days, one receipt per payment.
    A shared name wins over a nearer date, and lets the charge come later (made when goods ship)."""
    pairs = []
    for r in receipts:
        total = float(r["total"])
        for t in txns:
            if t["amount"] >= 0:
                continue
            off = abs(-float(t["amount"]) - total)
            later = (t["local_date"] - r["day"]).days
            days = abs(later)
            if off <= max(0.005, total * 0.01) and days <= SHIPPED_DAYS:
                stranger = not (words(r.get("merchant")) & words(f"{t.get('payee')} {t.get('description')}"))
                if days > NEAR_DAYS and (stranger or later < 0):
                    continue
                pairs.append((stranger, round(off, 2), days, r["id"], t["txn_key"]))
    got: dict = {}
    taken: set = set()
    for *_, rid, key in sorted(pairs):
        if rid not in got and key not in taken:
            got[rid] = key
            taken.add(key)
    return got


def totals(txns: list[dict]) -> tuple[list[str], list[dict]]:
    """Months (oldest first) and, per category, the money out in each; a refunded purchase is left out."""
    months = sorted({t["local_date"].strftime("%Y-%m") for t in txns})
    by: dict = {}
    for t in txns:
        if t["amount"] < 0 and t["category"] != NOT_SPENDING and not t.get("refunded"):
            row = by.setdefault(t["category"], dict.fromkeys(months, 0.0))
            row[t["local_date"].strftime("%Y-%m")] -= float(t["amount"])
    rows = [{"category": c, "months": [round(v[m], 2) for m in months], "total": round(sum(v.values()), 2)} for c, v in by.items()]
    return months, sorted(rows, key=lambda r: -r["total"])


def register(app, pg_dsn: str, gold_db: str) -> None:
    import duckdb
    import psycopg
    from fastapi import HTTPException, Request
    from psycopg.rows import dict_row

    def pg():
        return psycopg.connect(pg_dsn, row_factory=dict_row)

    def bank(since: dt.date) -> list[dict] | None:
        try:
            con = duckdb.connect(gold_db, read_only=True)
        except duckdb.Error:
            return None
        try:
            cur = con.execute(
                "select txn_key, account_id, local_date, amount::double as amount, payee, description, institution, category, category_source "
                "from transactions_categorized where local_date >= ? and not coalesce(is_transfer, false) "
                "and not coalesce(is_investment, false) order by local_date desc, txn_key", [since])
            names = [c[0] for c in cur.description]
            return [dict(zip(names, r)) for r in cur.fetchall()]
        except duckdb.Error:
            return None
        finally:
            con.close()

    @app.get("/api/spending")
    def spending(months: int = 6):
        months = max(1, min(months, 60))
        today = dt.date.today()
        since = first_month(today, months)
        rows = bank(since)
        with pg() as conn:
            rules = {r["payee"]: (r["category"], r["source"]) for r in conn.execute("select payee, category, source from spend_rules")}
            receipts = conn.execute(
                "select r.id, r.day, r.merchant, r.total::float8 as total, r.items, coalesce(e.subject, r.subject) as subject, "
                "coalesce(e.message_id, r.proton_id) as message_id from receipts r left join emails e on e.id = r.email_id "
                "where r.status = 'receipt' and r.day >= %s order by r.day desc limit 2000",
                (since - dt.timedelta(days=SHIPPED_DAYS),)).fetchall()
            state = dict(conn.execute(
                "select count(*) filter (where status = 'receipt') as found, count(*) as read from receipts").fetchone())
            waiting = conn.execute("select detail, ran, ok from sync_state where name = 'receipts'").fetchone()
        txns = marked(rows or [], rules)
        paired = match(receipts, txns)
        by_txn = {key: rid for rid, key in paired.items()}
        by_id = {r["id"]: r for r in receipts}
        for t in txns:
            t["receipt"] = by_id.get(by_txn.get(t["txn_key"]))
        unknown: dict = {}
        for t in txns:
            if t["category"] == UNKNOWN and t["amount"] < 0 and not t["refunded"] and t["key"]:
                u = unknown.setdefault(t["key"], {"key": t["key"], "example": t["payee"] or t["description"],
                                                  "n": 0, "total": 0.0, "suggested": t["suggested"]})
                u["n"] += 1
                u["total"] = round(u["total"] - t["amount"], 2)
        names, table = totals(txns)
        return {"available": rows is not None, "categories": CATEGORIES, "months": names, "table": table,
                "unknown": sorted(unknown.values(), key=lambda u: -u["total"]), "transactions": txns[:1000],
                "unmatched": [r for r in receipts if r["id"] not in paired][:200],
                "receipts": {**state, "matched": len(paired), "last": waiting}}

    async def body_of(request: Request) -> dict:
        try:
            body = await request.json()
        except ValueError:
            raise HTTPException(400, "not JSON")
        if not isinstance(body, dict):
            raise HTTPException(400, "not an object")
        return body

    @app.post("/api/spending/category")
    async def category(request: Request):
        body = await body_of(request)
        key, value = body.get("payee"), body.get("category")
        if not isinstance(key, str) or not key or key != payee_key(key) or (value is not None and value not in CATEGORIES):
            raise HTTPException(400, "a known payee and category are needed")
        with pg() as conn:
            if value is None:
                conn.execute("delete from spend_rules where payee = %s", (key,))
            else:
                conn.execute("insert into spend_rules (payee, category, source) values (%s, %s, 'you') on conflict (payee) "
                             "do update set category = excluded.category, source = 'you', updated = now()", (key, value))
        return {}

    @app.post("/api/spending/receipt/dismiss")
    async def dismiss(request: Request):
        rid = (await body_of(request)).get("id")
        if not isinstance(rid, int):
            raise HTTPException(400, "id is needed")
        with pg() as conn:
            conn.execute("update receipts set status = 'dismissed' where id = %s", (rid,))
        return {}
