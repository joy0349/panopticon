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


if __name__ == "__main__":
    unittest.main()
