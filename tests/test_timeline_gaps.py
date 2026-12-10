import datetime as dt
import io
import json
import pathlib
import sys
import unittest
import zoneinfo

root = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "api"), str(root / "importers")]

import recur
import takeout

D = dt.date
try:
    NY = zoneinfo.ZoneInfo("America/New_York")
except zoneinfo.ZoneInfoNotFoundError:  # Windows without the tzdata package
    NY = None


class Repeats(unittest.TestCase):
    def hits(self, start, rule, first, n):
        return [d for d in (first + dt.timedelta(i) for i in range(n)) if recur.occurs(start, rule, d)]

    def test_weekly_with_days_interval_and_until(self):
        got = self.hits(D(2026, 9, 7), "FREQ=WEEKLY;BYDAY=MO,WE;INTERVAL=2;UNTIL=20260923T035959Z;WKST=SU", D(2026, 9, 1), 40)
        self.assertEqual(got, [D(2026, 9, 7), D(2026, 9, 9), D(2026, 9, 21), D(2026, 9, 23)])

    def test_count_and_default_weekday(self):
        self.assertEqual(self.hits(D(2026, 10, 1), "FREQ=WEEKLY;COUNT=3", D(2026, 10, 1), 60),
                         [D(2026, 10, 1), D(2026, 10, 8), D(2026, 10, 15)])

    def test_monthly_and_yearly(self):
        self.assertEqual(self.hits(D(2026, 1, 9), "FREQ=MONTHLY;BYDAY=2FR", D(2026, 2, 1), 59), [D(2026, 2, 13), D(2026, 3, 13)])
        self.assertEqual(self.hits(D(2026, 1, 31), "FREQ=MONTHLY;BYMONTHDAY=-1", D(2026, 2, 1), 28), [D(2026, 2, 28)])
        self.assertTrue(recur.occurs(D(2000, 5, 4), "FREQ=YEARLY", D(2026, 5, 4)))
        self.assertFalse(recur.occurs(D(2000, 5, 4), "FREQ=YEARLY", D(1999, 5, 4)))

    @unittest.skipUnless(NY, "no time zone data")
    def test_same_local_time_across_a_clock_change(self):
        start = dt.datetime(2026, 10, 26, 9, tzinfo=NY).astimezone(dt.timezone.utc)
        e = {"start_ts": start, "end_ts": start + dt.timedelta(hours=1), "all_day": False, "rrule": "FREQ=WEEKLY", "summary": "x"}
        [got] = recur.on([e], D(2026, 11, 9), NY)
        self.assertEqual((got["start_ts"].astimezone(NY).hour, got["end_ts"].astimezone(NY).hour, got["recurring"]), (9, 10, True))
        self.assertNotIn("rrule", got)


class Payments(unittest.TestCase):
    def test_wallet_keeps_no_card_digits(self):
        data = {"transactions": [{"counterpartyDetails": {"name": "Shop"}, "occurredTime": "2024-03-02 10:00:00 UTC",
                                  "status": "SUCCESS", "receipts": [{"item": [{"name": "Tea"}]}],
                                  "paymentMethods": [{"panLastDigits": "9876", "displayName": "Visa 9876"}]}]}
        [(_, row)] = list(takeout.wallet(io.BytesIO(json.dumps(data).encode()), "x"))
        self.assertNotIn("9876", str(row))
        self.assertIn("Tea", str(row))

    @unittest.skipUnless(NY, "no time zone data")
    def test_pay_csv(self):
        text = ("Time,Transaction ID,Description,Product,Payment method,Status,Amount\n"
                "\"Mar 2, 2024, 1:05\u202fPM\",X1,App,Google Play,Visa 9876,Complete,USD\u00a09.99\n")
        [(_, row)] = list(takeout.pay(io.BytesIO(text.encode()), "x"))
        self.assertIn("USD 9.99", str(row))
        self.assertNotIn("9876", str(row))

    def test_only_these_files(self):
        self.assertIs(takeout.handler_for("Takeout/Google Pay/Google transactions/transactions_1.csv"), takeout.pay)
        self.assertIs(takeout.handler_for("Takeout/Google Wallet/Transactions/Transactions.json"), takeout.wallet)
        self.assertIsNone(takeout.payment_handler("Takeout/Google Pay/Your payment methods/Methods.csv"))


if __name__ == "__main__":
    unittest.main()
