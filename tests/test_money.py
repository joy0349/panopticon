import datetime as dt
import json
import pathlib
import sys
import unittest

root = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "api"), str(root / "importers")]

import money
import receipts

D = dt.date(2026, 11, 10)


class Spending(unittest.TestCase):
    def test_one_name_per_payee(self):
        self.assertEqual(money.payee_key("TRADER JOE'S #552 11/03"), "trader joe's")
        self.assertEqual(money.payee_key(None, "SQ *Blue Cafe 8842"), "sq blue cafe")
        key = money.payee_key("Shop 12")
        self.assertEqual(money.payee_key(key), key)

    def test_your_rule_wins_and_a_proposal_is_only_a_proposal(self):
        txns = [{"payee": "Shop", "category": "uncategorized"}, {"payee": "Cafe", "category": "dining", "category_source": "rule"}]
        a, b = money.categorised(txns, {"shop": ("travel", "model"), "cafe": ("groceries", "you")})
        self.assertEqual((a["category"], a["suggested"], b["category"], b["category_source"]), ("uncategorized", "travel", "groceries", "you"))

    def test_matching(self):
        t = lambda k, a, off, p: {"txn_key": k, "amount": a, "local_date": D + dt.timedelta(days=off), "payee": p, "description": ""}
        txns = [t("a", -20.0, 0, "Other"), t("b", -20.0, 2, "Blue Cafe"), t("c", -99.0, 12, "Late"), t("d", 20.0, 0, "Blue Cafe")]
        got = money.match([{"id": 1, "total": 20.0, "day": D, "merchant": "Blue Cafe"}, {"id": 2, "total": 20.1, "day": D, "merchant": "X"},
                           {"id": 3, "total": 99.0, "day": D, "merchant": "Late"}], txns)
        self.assertEqual(got, {1: "b", 2: "a"})

    def test_a_later_charge_needs_the_same_name(self):
        t = lambda k, off, p: {"txn_key": k, "amount": -30.0, "local_date": D + dt.timedelta(days=off), "payee": p, "description": ""}
        r = [{"id": 1, "total": 30.0, "day": D, "merchant": "Blue Cafe"}]
        self.assertEqual(money.match(r, [t("a", 8, "Blue Cafe")]), {1: "a"})
        self.assertEqual(money.match(r, [t("a", 8, "Other"), t("b", -8, "Blue Cafe"), t("c", 12, "Blue Cafe")]), {})

    def test_month_totals_ignore_money_in(self):
        months, rows = money.totals([{"local_date": D, "amount": -5.0, "category": "dining"}, {"local_date": D, "amount": 90.0, "category": "dining"},
                                    {"local_date": D, "amount": -70.0, "category": "not spending"}])
        self.assertEqual((months, rows), (["2026-11"], [{"category": "dining", "months": [5.0], "total": 5.0}]))


class Counting(unittest.TestCase):
    def t(self, key, amount, off, payee="Samsung", account="card", **more):
        return {"txn_key": key, "amount": amount, "local_date": D + dt.timedelta(days=off), "payee": payee,
                "description": "", "account_id": account, **more}

    def test_a_refund_takes_back_one_purchase_of_the_same_payee_and_amount(self):
        rows = [self.t("old", -50.0, 0), self.t("new", -50.0, 3), self.t("back", 50.0, 5), self.t("elsewhere", 20.0, 5),
                self.t("kept", -20.0, 0, account="bank"), self.t("early", 9.0, 0), self.t("after", -9.0, 1),
                self.t("odd", -30.0, 0), self.t("part", 29.0, 2), self.t("stale", -7.0, 0), self.t("late", 7.0, 90)]
        self.assertEqual(money.refunded(rows), {"new"})

    def test_what_counts_as_spending(self):
        rows = [self.t("a", -5.0, 0, "Cafe"), self.t("b", -6.0, 0, "Own Card"), self.t("c", -7.0, 0, is_transfer=True),
                self.t("d", 8.0, 0, "Pay"), self.t("e", -9.0, 0, "Broker", is_investment=True)]
        got = money.marked(rows, {"own card": ("not spending", "you"), "cafe": ("not spending", "model")})
        self.assertEqual([t["txn_key"] for t in got if t["spending"]], ["a"])

    def test_the_span_has_as_many_months_as_asked(self):
        today = dt.date(2026, 12, 8)
        self.assertEqual([money.first_month(today, n) for n in (1, 3, 6, 24)],
                         [dt.date(2026, 12, 1), dt.date(2026, 10, 1), dt.date(2026, 7, 1), dt.date(2025, 1, 1)])

    def test_the_last_days_before_a_pull_are_not_yet_complete(self):
        zone = dt.timezone(dt.timedelta(hours=-5))
        self.assertEqual(money.covered_through(dt.datetime(2026, 12, 8, 7, 34), zone), dt.date(2026, 12, 3))
        self.assertIsNone(money.covered_through(None, zone))


class Receipts(unittest.TestCase):
    def test_a_total_must_be_written_in_the_email(self):
        body = "Thanks!\nTea 3.50\nTotal: $1,204.50\n"
        reply = {"purchase": True, "merchant": "Shop", "total": 1204.5, "currency": "USD", "items": ["Tea"]}
        self.assertEqual(receipts.judge(json.dumps(reply), body)["status"], "receipt")
        self.assertEqual(receipts.judge(json.dumps({**reply, "total": 1208.0}), body)["status"], "rejected")
        self.assertEqual(receipts.judge(json.dumps({**reply, "purchase": False}), body)["status"], "not")
        self.assertEqual(receipts.judge("sorry", body)["status"], "unreadable")

    def test_mail_that_may_explain_a_payment(self):
        pay = lambda a, p: {"amount": -a, "local_date": D, "payee": p, "description": ""}
        def mail(ref, off, name, subject, value, read=False):
            return {"ref": ref, "day": D + dt.timedelta(days=off), "name": name, "addr": "", "subject": subject,
                    "amounts": {value}, "read": read}
        box = [mail("far", -20, "Blue Cafe", "receipt", 12.0), mail("other", 0, "News", "hello", 12.0),
               mail("cafe", -5, "Blue Cafe", "receipt", 12.0), mail("done", 0, "Blue Cafe", "receipt", 12.0, read=True),
               mail("tea", 1, "Tea", "your order", 7.5)]
        got = receipts.candidates([pay(12.0, "Blue Cafe"), pay(7.5, "Tea House")], box)
        self.assertEqual([(m["ref"], v) for m, v in got], [("cafe", 12.0), ("tea", 7.5), ("other", 12.0)])

    def test_long_mail_shows_the_amount_looked_for(self):
        body = "head " * 2000 + "Charged $41.07" + " tail" * 2000 + " total savings" + " end" * 900
        self.assertIn("$41.07", receipts.excerpt(body, around=41.07))

    def test_long_mail_keeps_the_total(self):
        body = "head " * 2000 + "Total $9.99" + " tail" * 2000
        cut = receipts.excerpt(body)
        self.assertLess(len(cut), 3000)
        self.assertIn("Total $9.99", cut)


class Transactions(unittest.TestCase):
    def t(self, key, amount, off, payee="Cafe", **more):
        return {"txn_key": key, "amount": amount, "local_date": D + dt.timedelta(days=off), "payee": payee, "description": "",
                "account_id": "card", "category": "dining", "source": "bank", "timestamp_utc": None, **more}

    def test_every_line_has_one_kind(self):
        rows = money.marked([self.t("a", -5.0, 0), self.t("b", 9.0, 0, "Pay"), self.t("c", -7.0, 0, is_transfer=True),
                             self.t("d", -8.0, 0, "Broker", is_investment=True), self.t("e", -50.0, 0, "Shop"), self.t("f", 50.0, 3, "Shop"),
                             self.t("g", -4.0, 0, "Own", category="not spending")], {})
        self.assertEqual({r["txn_key"]: r["kind"] for r in rows},
                         {"a": "spending", "b": "income", "c": "transfer", "d": "investment", "e": "refunded", "f": "income", "g": "not spending"})
        e, f = (r for r in rows if r["txn_key"] in ("e", "f"))
        self.assertEqual((e["refunded_by"], f["refund_of"]), ("f", "e"))

    def test_filters(self):
        rows = [self.t("a", -5.0, 0, "Blue Cafe", kind="spending", account="Bank"), self.t("b", -90.0, 1, "Shop", kind="spending", category="shopping"),
                self.t("c", 20.0, 2, "Pay", kind="income", category="other"), money.receipt_row(
                    {"id": 7, "day": D, "merchant": "Blue Cafe", "total": 12.0, "items": ["latte"], "subject": "Your receipt"})]
        for r in rows[:3]:
            r.update(key=money.payee_key(r["payee"]), receipt=None)
        run = lambda **kw: [t["txn_key"] for t in money.select(rows, money.Filters(**kw))]
        self.assertEqual(run(), ["c", "b", "receipt:7", "a"])  # newest first; same day and no time: by key, reversed
        self.assertEqual(sorted(run(q="blue")), ["a", "receipt:7"])
        self.assertEqual(run(source="receipt"), ["receipt:7"])
        self.assertEqual(run(source="bank", sort="amount"), ["b", "c", "a"])
        self.assertEqual(run(category="shopping"), ["b"])  # a receipt has no category, so it drops out
        self.assertEqual(run(kind="income"), ["c"])
        self.assertEqual(run(low=50), ["b"])
        self.assertEqual(run(since=D + dt.timedelta(days=1), until=D + dt.timedelta(days=1)), ["b"])
        self.assertEqual(run(receipt="with"), ["receipt:7"])  # a receipt-only row is a receipt; lines without one are not
        self.assertEqual(run(sort="date", reverse=True)[0], "a")

    def test_a_receipt_only_row_never_counts_as_spending(self):
        r = money.receipt_row({"id": 1, "day": D, "merchant": "X", "total": 9.5, "items": [], "subject": "s"})
        self.assertEqual((r["source"], r["kind"], r["spending"], r["amount"]), ("receipt", "receipt", False, -9.5))

    def test_csv_does_not_run_as_a_formula(self):
        out = money.as_csv([self.t("a", -5.0, 0, "=HYPERLINK(1)", kind="spending", pending=False)])
        self.assertIn("'=HYPERLINK(1)", out)
        self.assertTrue(out.splitlines()[0].startswith("date,time_utc,source,kind,amount"))
        self.assertIn(",-5.00,", out)

    def test_amazon_orders_that_add_up(self):
        item = lambda o, total: {"order_id": o, "ts": dt.datetime(2026, 11, 9), "title": "thing", "qty": 1, "total": total}
        got = money.amazon_orders([item("A", 10.0), item("A", 20.0), item("B", 99.0)], -30.5)
        self.assertEqual([o["order_id"] for o in got], ["A"])
        self.assertEqual(got[0]["total"], 30.0)


class Habits(unittest.TestCase):
    def spend(self, days):
        return [{"txn_key": f"k{i}", "local_date": d, "amount": -a, "payee": p, "description": "", "key": money.payee_key(p), "category": "dining"}
                for i, (d, a, p) in enumerate(days)]

    def test_a_monthly_charge_is_found_and_a_changing_one_is_not(self):
        sub = [(dt.date(2026, 9, 5), 9.99, "Stream"), (dt.date(2026, 10, 5), 9.99, "Stream"), (dt.date(2026, 11, 4), 9.99, "Stream"),
               (dt.date(2026, 9, 7), 20.0, "Gas"), (dt.date(2026, 10, 7), 61.0, "Gas"), (dt.date(2026, 11, 7), 20.0, "Gas"),
               (dt.date(2026, 7, 1), 5.0, "Old"), (dt.date(2026, 8, 1), 5.0, "Old"), (dt.date(2026, 9, 1), 5.0, "Old")]
        got = money.recurring(self.spend(sub), dt.date(2026, 11, 10))
        self.assertEqual([(r["name"], r["amount"], r["next"]) for r in got], [("Stream", 9.99, "2026-12-04")])

    def test_this_month_against_the_same_point_last_month(self):
        rows = self.spend([(dt.date(2026, 10, 3), 10, "A"), (dt.date(2026, 10, 20), 100, "A"), (dt.date(2026, 11, 2), 30, "A"), (dt.date(2026, 11, 9), 5, "A")])
        s = money.summary(rows, dt.date(2026, 11, 10), dt.date(2026, 11, 6), dt.date(2026, 9, 1))
        self.assertEqual((s["month"], s["day"], s["so_far"], s["before"]), ("2026-11", "2026-11-06", 30.0, 10.0))  # the 9th is past the feed
        self.assertEqual((s["usual"], s["usual_months"]), (110.0, 1))  # October was whole; September has no spending, so it adds nothing

    def test_weekday_averages_use_the_days_of_that_name(self):
        rows = self.spend([(dt.date(2026, 11, 2), 10, "A"), (dt.date(2026, 11, 9), 30, "A"), (dt.date(2026, 11, 3), 500, "B")])  # two Mondays, one Tuesday
        h = money.habits(rows, dt.date(2026, 11, 2), dt.date(2026, 11, 10))
        self.assertEqual((h["weekday"][0]["average"], h["weekday"][1]["average"]), (20.0, 250.0))
        self.assertEqual([z["n"] for z in h["sizes"]], [0, 2, 0, 1])


if __name__ == "__main__":
    unittest.main()
