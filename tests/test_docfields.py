import datetime as dt
import json
import pathlib
import sys
import unittest

sys.path[:0] = [str(pathlib.Path(__file__).resolve().parents[1] / "api")]

import docfields

TEXT = "ACME Payroll. Pay date 11/14/2026. Gross pay 1,200.00 Taxes 180.50 Net pay 1,019.50 Account 000123456789"


def reply(**over):
    base = {"kind": "pay stub", "issuer": "ACME 000123456789", "date": "2026-11-14", "due": "", "period_start": "1999-01-01",
            "period_end": "", "total": None, "gross": 1200.0, "net": 1019.5, "tax": 181.0}
    return json.dumps({**base, **over})


class Fields(unittest.TestCase):
    def test_only_what_the_page_supports(self):
        got = docfields.judge(reply(), TEXT)
        self.assertEqual(got, {"kind": "pay stub", "issuer": "ACME", "date": "2026-11-14", "gross": 1200.0, "net": 1019.5})

    def test_swapped_columns_and_junk(self):
        self.assertNotIn("gross", docfields.judge(reply(gross=180.5, net=1200.0), TEXT))
        self.assertIsNone(docfields.judge("no", TEXT))

    def test_an_offer_with_a_salary_is_not_a_pay_stub(self):
        offer = "We are pleased to offer you an employment opportunity. Salary 1,200.00 per pay period, less deductions."
        got = docfields.judge(reply(), offer)
        self.assertEqual(got["kind"], "offer letter")
        self.assertFalse({"gross", "net", "tax"} & set(got))

    def test_offer_wording_outranks_other_and_letter(self):
        offer = "We are pleased to offer you an employment opportunity."
        for kind in ("other", "letter"):
            self.assertEqual(docfields.judge(reply(kind=kind), offer)["kind"], "offer letter")
        self.assertEqual(docfields.judge(reply(kind="contract or lease"), offer)["kind"], "contract or lease")

    def test_an_audit_report_is_other_but_a_signed_offer_stays_one(self):
        audit = "Review Documents for Offer. Final Audit Report. Offer of Employment. Status: Signed"
        for kind in ("offer letter", "other", "letter", "pay stub"):
            self.assertEqual(docfields.judge(reply(kind=kind), audit)["kind"], "other")
        signed = "We are pleased to offer you a position. " + "Terms follow. " * 60 + "Final Audit Report"
        self.assertEqual(docfields.judge(reply(kind="offer letter"), signed)["kind"], "offer letter")

    def test_a_pay_stub_needs_the_words_of_one(self):
        got = docfields.judge(reply(), "Site pass. Total 1,200.00, issued 11/14/2026.")
        self.assertEqual(got["kind"], "other")
        self.assertNotIn("gross", got)
        self.assertEqual(docfields.judge(reply(), TEXT)["kind"], "pay stub")

    def test_year_totals_count_a_stub_once(self):
        f = {"kind": "pay stub", "issuer": "A", "date": "2026-11-14", "gross": 100.0, "net": 80.0}
        rows = [{"doc_id": n, "title": "t", "fields": f} for n in (1, 2)]
        rows.append({"doc_id": 3, "title": "bill", "fields": {"kind": "invoice or bill", "due": "2026-12-10", "total": 5.0}})
        got = docfields.paperwork(rows, dt.date(2026, 12, 4))
        self.assertEqual((got["years"], len(got["due"])), ([{"year": "2026", "stubs": 1, "gross": 100.0, "net": 80.0, "tax": 0.0}], 1))


if __name__ == "__main__":
    unittest.main()
