"""Spending: bank transactions by category, the person's own corrections, and receipts read from
email (importers/receipts.py) beside the payments they belong to.

A category comes from, in order: what the person set here, then the analytics build (their override
file, merchant code, generic payee rules). What the local model proposes is only a proposal."""
import csv
import datetime as dt
import io
import os
import re
import statistics
import zoneinfo

CATEGORIES = ("groceries", "dining", "transport", "travel", "shopping", "media & subscriptions", "utilities",
              "housing", "insurance", "education", "health & fitness", "fees & interest", "cash",
              "payments to people & wallets", "other", "not spending")
UNKNOWN = "uncategorized"
NOT_SPENDING = "not spending"  # a card payment or a move between own accounts the bank feed did not pair
NEAR_DAYS = 3
SHIPPED_DAYS = 10  # a charge this long after the receipt still counts when the names agree
REFUND_DAYS = 60  # money back this long after a purchase can still be its refund
LATE_DAYS = 4     # a charge can reach the bank feed this long after its date (seen 2026-12)
DETAIL = ("txn_key, account_id, timestamp_utc, posted_utc, local_date, amount::double as amount, payee, description, institution, mcc, "
          "is_pending, category, category_source, is_transfer, is_investment, transfer_pair from transactions_categorized")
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


def refund_pairs(txns: list[dict]) -> dict:
    """{purchase key: key of the refund that paid it back}: money into the same account from the same payee,
    of the same amount, no earlier than the purchase. Each refund takes back one purchase, the latest first."""
    bought: dict = {}
    for t in sorted(txns, key=lambda t: (t["local_date"], t["txn_key"])):
        if t["amount"] < 0 and not t.get("is_transfer"):
            what = (t.get("account_id"), payee_key(t.get("payee"), t.get("description")), round(-float(t["amount"]), 2))
            bought.setdefault(what, []).append(t)
    out: dict = {}
    for t in sorted(txns, key=lambda t: (t["local_date"], t["txn_key"])):
        if t["amount"] > 0 and not t.get("is_transfer"):
            what = (t.get("account_id"), payee_key(t.get("payee"), t.get("description")), round(float(t["amount"]), 2))
            for p in reversed(bought.get(what, [])):
                if p["txn_key"] not in out and 0 <= (t["local_date"] - p["local_date"]).days <= REFUND_DAYS:
                    out[p["txn_key"]] = t["txn_key"]
                    break
    return out


def refunded(txns: list[dict]) -> set:
    """Keys of purchases that were paid back (see `refund_pairs`)."""
    return set(refund_pairs(txns))


def marked(txns: list[dict], rules: dict) -> list[dict]:
    """Categorised, each saying whether it was refunded and whether it counts as spending. Every page
    that totals spending uses this, so that they agree. `refunded_by` / `refund_of` name the other side
    of a refund; `kind` is one word for what the row is (see `kind_of`)."""
    pairs = refund_pairs(txns)
    back = {refund: purchase for purchase, refund in pairs.items()}
    out = categorised(txns, rules)
    for t in out:
        t["refunded"] = t["txn_key"] in pairs
        t["refunded_by"] = pairs.get(t["txn_key"])
        t["refund_of"] = back.get(t["txn_key"])
        t["spending"] = bool(t["amount"] < 0 and not t.get("is_transfer") and not t.get("is_investment")
                             and t["category"] != NOT_SPENDING and not t["refunded"])
        t["kind"] = kind_of(t)
    return out


def kind_of(t: dict) -> str:
    """What a bank line is: spending, refunded, not spending (set by you), transfer, investment, income."""
    if t.get("is_investment"):
        return "investment"
    if t.get("is_transfer"):
        return "transfer"
    if t["amount"] >= 0:
        return "income"
    if t.get("refunded"):
        return "refunded"
    if t.get("category") == NOT_SPENDING:
        return "not spending"
    return "spending"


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


SIZES = (("Under $10", 0, 10), ("$10 to $50", 10, 50), ("$50 to $200", 50, 200), ("Over $200", 200, 10**9))
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
KINDS = ("spending", "refunded", "not spending", "transfer", "investment", "income")


def month_of(d: dt.date) -> str:
    return d.strftime("%Y-%m")


def summary(spend: list[dict], today: dt.date, through: dt.date | None, start: dt.date | None) -> dict:
    """This month so far against the same point last month, and the usual month. `spend` are spending rows.
    A day after `through` is unknown, so the comparison stops there; a month counts as usual only when the
    ledger covers it whole."""
    cut = min(today, through) if through else today
    first = cut.replace(day=1)
    last_end = first - dt.timedelta(days=1)
    last_first = last_end.replace(day=1)
    last_cut = last_end.replace(day=min(cut.day, last_end.day))
    now = [t for t in spend if first <= t["local_date"] <= cut]
    before = [t for t in spend if last_first <= t["local_date"] <= last_cut]
    whole = {}
    for t in spend:
        whole[month_of(t["local_date"])] = whole.get(month_of(t["local_date"]), 0.0) - float(t["amount"])
    begins = start.replace(day=1) if start and start.day <= 3 else (start.replace(day=28) + dt.timedelta(days=4)).replace(day=1) if start else None
    usual = [v for m, v in whole.items() if begins and m >= month_of(begins) and m < month_of(first)]
    return {"month": month_of(cut), "day": cut.isoformat(), "so_far": round(-sum(float(t["amount"]) for t in now), 2),
            "so_far_n": len(now), "before": round(-sum(float(t["amount"]) for t in before), 2) if start and last_cut >= start else None,
            "usual": round(sum(usual) / len(usual), 2) if usual else None, "usual_months": len(usual)}


def payees(spend: list[dict], limit: int = 40) -> list[dict]:
    by: dict = {}
    for t in spend:
        if not t["key"]:
            continue
        p = by.setdefault(t["key"], {"key": t["key"], "names": {}, "n": 0, "total": 0.0, "category": t["category"]})
        name = t.get("payee") or t.get("description") or t["key"]
        p["names"][name] = p["names"].get(name, 0) + 1
        p["n"] += 1
        p["total"] -= float(t["amount"])
    rows = [{"key": p["key"], "name": max(p["names"], key=p["names"].get), "n": p["n"], "total": round(p["total"], 2),
             "average": round(p["total"] / p["n"], 2), "category": p["category"]} for p in by.values()]
    return sorted(rows, key=lambda r: -r["total"])[:limit]


def recurring(spend: list[dict], today: dt.date) -> list[dict]:
    """Payees charged about every month for about the same amount (at least three times, the last within
    45 days): subscriptions and bills. Weekly, yearly and variable charges are not looked for."""
    by: dict = {}
    for t in spend:
        if t["key"]:
            by.setdefault(t["key"], []).append(t)
    out = []
    for key, rows in by.items():
        rows = sorted(rows, key=lambda t: (t["local_date"], t["txn_key"]))
        if len(rows) < 3 or (today - rows[-1]["local_date"]).days > 45:
            continue
        gaps = [(b["local_date"] - a["local_date"]).days for a, b in zip(rows, rows[1:])]
        amounts = [-float(t["amount"]) for t in rows]
        mid = statistics.median(amounts)
        if not all(24 <= g <= 38 for g in gaps) or any(abs(a - mid) > max(1.0, mid * 0.1) for a in amounts):
            continue
        every = round(statistics.median(gaps))
        names: dict = {}
        for t in rows:
            n = t.get("payee") or t.get("description") or key
            names[n] = names.get(n, 0) + 1
        out.append({"key": key, "name": max(names, key=names.get), "n": len(rows), "amount": round(mid, 2),
                    "last": rows[-1]["local_date"].isoformat(), "next": (rows[-1]["local_date"] + dt.timedelta(days=every)).isoformat(),
                    "category": rows[-1]["category"], "total": round(sum(amounts), 2)})
    return sorted(out, key=lambda r: -r["amount"])


def habits(spend: list[dict], first: dt.date, last: dt.date) -> dict:
    """Spending by weekday (the average for a day of that name, not the total) and by size of purchase,
    for the days from `first` to `last`."""
    spend = [t for t in spend if first <= t["local_date"] <= last]
    days = [0] * 7
    for i in range(max(0, (last - first).days + 1)):
        days[(first + dt.timedelta(days=i)).weekday()] += 1
    week = [{"day": WEEKDAYS[i], "total": 0.0, "n": 0, "days": days[i]} for i in range(7)]
    sizes = [{"label": label, "n": 0, "total": 0.0} for label, _, _ in SIZES]
    for t in spend:
        w = week[t["local_date"].weekday()]
        w["total"] -= float(t["amount"])
        w["n"] += 1
        cost = -float(t["amount"])
        for row, (_, low, high) in zip(sizes, SIZES):
            if low <= cost < high:
                row["n"] += 1
                row["total"] += cost
                break
    for w in week:
        w["average"] = round(w["total"] / w["days"], 2) if w["days"] else None
        w["total"] = round(w["total"], 2)
    for z in sizes:
        z["total"] = round(z["total"], 2)
    return {"weekday": week, "sizes": sizes, "purchases": len(spend),
            "total": round(-sum(float(t["amount"]) for t in spend), 2)}


class Filters:
    """What the Transactions page asks for. Everything is optional."""

    def __init__(self, since=None, until=None, q="", category="", account="", kind="", payee="", source="both",
                 low=None, high=None, receipt="", sort="date", reverse=False):
        self.since, self.until, self.q, self.category, self.account = since, until, q.strip().lower(), category, account
        self.kind, self.payee, self.source, self.low, self.high = kind, payee, source, low, high
        self.receipt, self.sort, self.reverse = receipt, sort, reverse


def receipt_row(r: dict) -> dict:
    """An email receipt no bank line was found for, shaped like a transaction (money out, no account)."""
    return {"txn_key": f"receipt:{r['id']}", "source": "receipt", "local_date": r["day"], "timestamp_utc": None,
            "amount": -float(r["total"]), "payee": r["merchant"], "description": ", ".join(r.get("items") or []) or r.get("subject"),
            "institution": None, "account_id": None, "account": None, "category": None, "category_source": None,
            "suggested": None, "key": payee_key(r["merchant"]), "kind": "receipt", "pending": False, "refunded": False,
            "spending": False, "mcc": None, "receipt": r, "receipt_id": r["id"]}


def row_text(t: dict) -> str:
    r = t.get("receipt") or {}
    return " ".join(str(x) for x in (t.get("payee"), t.get("description"), t.get("category"), t.get("institution"), t.get("account"),
                                     r.get("merchant"), r.get("subject"), " ".join(r.get("items") or [])) if x).lower()


def select(rows: list[dict], f: Filters) -> list[dict]:
    """The rows that pass every filter, in the order asked for. Receipt-only rows have no account, category
    or kind, so any filter on those leaves them out."""
    out = []
    for t in rows:
        if (f.since and t["local_date"] < f.since) or (f.until and t["local_date"] > f.until):
            continue
        if f.source in ("bank", "receipt") and t["source"] != f.source:
            continue
        cost = abs(float(t["amount"]))
        if (f.low is not None and cost < f.low) or (f.high is not None and cost > f.high):
            continue
        if f.q and f.q not in row_text(t):
            continue
        if f.payee and t["key"] != f.payee:
            continue
        if t["source"] == "receipt":
            if f.category or f.account or f.kind or f.receipt == "without":
                continue
        else:
            if f.category and t["category"] != f.category:
                continue
            if f.account and t["account_id"] != f.account:
                continue
            if f.kind and t["kind"] not in f.kind.split(","):
                continue
            if f.receipt == "with" and not t.get("receipt"):
                continue
            if f.receipt == "without" and t.get("receipt"):
                continue
        out.append(t)
    if f.sort == "amount":
        out.sort(key=lambda t: (abs(float(t["amount"])), t["txn_key"]), reverse=not f.reverse)
    else:
        out.sort(key=lambda t: (t["local_date"], str(t.get("timestamp_utc") or ""), t["txn_key"]), reverse=not f.reverse)
    return out


def safe_cell(value) -> str:
    """Spreadsheet programs run a cell that starts with = + - @ as a formula; a leading quote stops that."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def as_csv(rows: list[dict]) -> str:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["date", "time_utc", "source", "kind", "amount", "payee", "description", "account", "category", "category_source",
                "pending", "merchant_code", "receipt_merchant", "receipt_items"])
    for t in rows:
        r = t.get("receipt") or {}
        w.writerow([t["local_date"], t.get("timestamp_utc") or "", t["source"], t["kind"], f"{float(t['amount']):.2f}",
                    safe_cell(t.get("payee")), safe_cell(t.get("description")), safe_cell(t.get("account")), safe_cell(t.get("category")),
                    t.get("category_source") or "", "yes" if t.get("pending") else "", t.get("mcc") or "",
                    safe_cell(r.get("merchant")), safe_cell(", ".join(r.get("items") or []))])
    return out.getvalue()


def amazon_orders(rows: list[dict], amount: float) -> list[dict]:
    """Amazon orders (item rows of `purchases`) whose items add up to a payment, within a dollar or 2%."""
    orders: dict = {}
    for r in rows:
        o = orders.setdefault(r["order_id"], {"order_id": r["order_id"], "day": r["ts"].date().isoformat(), "total": 0.0, "items": []})
        o["total"] += float(r["total"] or 0)
        o["items"].append({"title": r["title"], "qty": r["qty"], "total": float(r["total"] or 0)})
    cost = abs(amount)
    return [{**o, "total": round(o["total"], 2)} for o in orders.values() if abs(o["total"] - cost) <= max(1.0, cost * 0.02)]


def register(app, pg_dsn: str, gold_db: str) -> None:
    import duckdb
    import psycopg
    from fastapi import HTTPException, Request, Response
    from psycopg.rows import dict_row

    zone = zoneinfo.ZoneInfo(os.environ.get("DEFAULT_TZ") or "UTC")

    def pg():
        return psycopg.connect(pg_dsn, row_factory=dict_row)

    def gold(sql: str, params: list | None = None) -> list[dict] | None:
        """Rows from the gold tables; None while they are being rebuilt."""
        try:
            con = duckdb.connect(gold_db, read_only=True)
        except duckdb.Error:
            return None
        try:
            cur = con.execute(sql, params or [])
            names = [c[0] for c in cur.description]
            return [dict(zip(names, r)) for r in cur.fetchall()]
        except duckdb.Error:
            return None
        finally:
            con.close()

    def ledger() -> list[dict] | None:
        """Every bank line, with the account's name. The whole ledger on purpose: a purchase of any day may
        be refunded later, and a transfer's other side may lie outside the span asked for."""
        rows = gold("select " + DETAIL + " order by timestamp_utc, txn_key")
        if rows is None:
            return None
        names = {a["account_id"]: a for a in gold("select account_id, institution, account_name from silver_accounts") or []}
        for t in rows:
            a = names.get(t["account_id"]) or {}
            t["account"] = " · ".join(x for x in (a.get("institution") or t.get("institution"), a.get("account_name")) if x) or None
            t["source"] = "bank"
            t["pending"] = bool(t.pop("is_pending", False))
            for k in ("timestamp_utc", "posted_utc"):  # the gold tables hold UTC without a zone; say so, or a browser reads them as local
                if isinstance(t.get(k), dt.datetime) and t[k].tzinfo is None:
                    t[k] = t[k].replace(tzinfo=dt.timezone.utc)
        return rows

    def through() -> dt.date | None:
        pulled = gold("select max(last_snapshot_utc) as at from silver_accounts")
        return covered_through(pulled[0]["at"] if pulled else None, zone)

    def rules_of(conn) -> dict:
        return {r["payee"]: (r["category"], r["source"]) for r in conn.execute("select payee, category, source from spend_rules")}

    def receipts_between(conn, since: dt.date, until: dt.date) -> list[dict]:
        return conn.execute(
            "select r.id, r.day, r.merchant, r.total::float8 as total, r.items, coalesce(e.subject, r.subject) as subject, "
            "coalesce(e.message_id, r.proton_id) as message_id from receipts r left join emails e on e.id = r.email_id "
            "where r.status = 'receipt' and r.day >= %s and r.day <= %s order by r.day desc limit 5000",
            (since - dt.timedelta(days=SHIPPED_DAYS), until + dt.timedelta(days=SHIPPED_DAYS))).fetchall()

    def counts(txns: list[dict]) -> list[dict]:
        """The lines a receipt can belong to: money out of a bank account that is not a transfer."""
        return [t for t in txns if t["amount"] < 0 and not t.get("is_transfer") and not t.get("is_investment")]

    def date_of(text: str | None, name: str) -> dt.date | None:
        if not text:
            return None
        try:
            return dt.date.fromisoformat(text)
        except ValueError:
            raise HTTPException(400, f"{name} must be a date like 2026-12-01")

    def number(text: str | None, name: str) -> float | None:
        if text in (None, ""):
            return None
        try:
            return float(text)
        except ValueError:
            raise HTTPException(400, f"{name} must be a number")

    @app.get("/api/spending")
    def spending(months: int = 6):
        months = max(1, min(months, 60))
        today = dt.datetime.now(zone).date()
        since = first_month(today, months)
        rows = ledger()
        done = through()
        with pg() as conn:
            rules = rules_of(conn)
            state = dict(conn.execute(
                "select count(*) filter (where status = 'receipt') as found, count(*) as read from receipts").fetchone())
            waiting = conn.execute("select detail, ran, ok from sync_state where name = 'receipts'").fetchone()
        txns = marked(rows or [], rules)
        everything = [t for t in txns if t["spending"]]
        spend = [t for t in everything if t["local_date"] >= since]
        unknown: dict = {}
        for t in spend:
            if t["category"] == UNKNOWN and t["key"]:
                u = unknown.setdefault(t["key"], {"key": t["key"], "example": t["payee"] or t["description"],
                                                  "n": 0, "total": 0.0, "suggested": t["suggested"]})
                u["n"] += 1
                u["total"] = round(u["total"] - t["amount"], 2)
        names, table = totals(spend)
        start = min((t["local_date"] for t in txns), default=None)
        last = min(today, done) if done else today
        return {"available": rows is not None, "categories": CATEGORIES, "months": names, "table": table, "since": since.isoformat(),
                "through": done.isoformat() if done else None, "today": today.isoformat(),
                "summary": summary(everything, today, done, start), "payees": payees(spend), "recurring": recurring(everything, today),
                "habits": habits(everything, max(since, start or since), last),
                "unknown": sorted(unknown.values(), key=lambda u: -u["total"]),
                "receipts": {**state, "last": waiting}}

    def table_rows(f: Filters | None = None) -> dict:
        """Every bank line marked and joined to its receipt, plus the receipts nothing was found for, filtered."""
        rows = ledger()
        today = dt.datetime.now(zone).date()
        with pg() as conn:
            rules = rules_of(conn)
            first = min((t["local_date"] for t in rows or []), default=today)
            got = receipts_between(conn, first, today)
        txns = marked(rows or [], rules)
        paired = match(got, counts(txns))
        by_txn = {key: rid for rid, key in paired.items()}
        by_id = {r["id"]: r for r in got}
        for t in txns:
            t["receipt"] = by_id.get(by_txn.get(t["txn_key"]))
        loose = [receipt_row(r) for r in got if r["id"] not in paired]
        everything = txns + loose
        return {"available": rows is not None, "rows": everything, "txns": txns, "receipts": got, "paired": paired}

    def filters_of(request: Request) -> Filters:
        q = request.query_params
        month = q.get("month") or ""
        since, until = date_of(q.get("since"), "since"), date_of(q.get("until"), "until")
        if month:
            try:
                since = dt.date.fromisoformat(month + "-01")
            except ValueError:
                raise HTTPException(400, "month must look like 2026-12")
            until = (since.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)
        kind = q.get("kind") or ""
        if any(k not in KINDS for k in kind.split(",") if k):
            raise HTTPException(400, "unknown kind")
        source = q.get("source") or "both"
        if source not in ("both", "bank", "receipt"):
            raise HTTPException(400, "source is both, bank or receipt")
        receipt = q.get("receipt") or ""
        if receipt not in ("", "with", "without"):
            raise HTTPException(400, "receipt is with or without")
        sort = q.get("sort") or "date"
        if sort not in ("date", "amount"):
            raise HTTPException(400, "sort is date or amount")
        return Filters(since, until, (q.get("q") or "")[:200], q.get("category") or "", q.get("account") or "", kind, q.get("payee") or "",
                       source, number(q.get("min"), "min"), number(q.get("max"), "max"), receipt, sort, q.get("dir") == "asc")

    @app.get("/api/transactions")
    def transactions(request: Request, offset: int = 0, limit: int = 100):
        f = filters_of(request)
        got = table_rows()
        found = select(got["rows"], f)
        bank = [t for t in found if t["source"] == "bank"]
        page = found[max(0, offset):max(0, offset) + max(1, min(limit, 500))]
        accounts = sorted({(t["account_id"], t["account"] or t["account_id"]) for t in got["txns"]}, key=lambda a: a[1])
        return {"available": got["available"], "count": len(found), "offset": max(0, offset), "rows": page,
                "spent": round(-sum(float(t["amount"]) for t in bank if t["spending"]), 2),
                "income": round(sum(float(t["amount"]) for t in bank if t["kind"] == "income"), 2),
                "categories": CATEGORIES, "accounts": [{"id": a, "label": n} for a, n in accounts], "kinds": KINDS,
                "receipt_only": sum(1 for t in found if t["source"] == "receipt")}

    @app.get("/api/transactions.csv")
    def transactions_csv(request: Request):
        found = select(table_rows()["rows"], filters_of(request))
        return Response(as_csv(found), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="transactions.csv"', "Cache-Control": "no-store"})

    @app.get("/api/transactions/{txn_key}")
    def transaction(txn_key: str):
        """What the page shows when a line is opened: the other side of a transfer or refund, the receipt,
        and Amazon orders that add up to the payment."""
        got = table_rows()
        index = {t["txn_key"]: t for t in got["txns"]}
        t = index.get(txn_key)
        if t is None:
            raise HTTPException(404, "no such transaction")

        def brief(other: dict | None) -> dict | None:
            return other and {k: other.get(k) for k in ("txn_key", "local_date", "amount", "payee", "description", "account", "category")}

        paired = None
        if t.get("transfer_pair"):
            paired = next((o for o in got["txns"] if o["transfer_pair"] == t["transfer_pair"] and o["txn_key"] != txn_key), None)
        orders: list[dict] = []
        if t["amount"] < 0 and not t.get("is_transfer"):
            with pg() as conn:
                items = conn.execute(
                    "select ts, order_id, title, qty, total::float8 as total from purchases where source = 'amazon' "
                    "and ts >= %s and ts < %s order by ts", (t["local_date"] - dt.timedelta(days=6), t["local_date"] + dt.timedelta(days=4))).fetchall()
            orders = amazon_orders(items, t["amount"])
        return {"txn_key": txn_key, "transfer": brief(paired), "refund_of": brief(index.get(t.get("refund_of") or "")),
                "refunded_by": brief(index.get(t.get("refunded_by") or "")), "receipt": t.get("receipt"), "amazon": orders,
                "posted_utc": t.get("posted_utc"), "mcc": t.get("mcc")}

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
