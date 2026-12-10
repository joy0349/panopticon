import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "api"))
import documents  # noqa: E402


class Documents(unittest.TestCase):
    def test_list_query(self):
        got = documents.list_params(q=" tax ", tag=3, correspondent=4, start="2020-01-02", order="best", page=0)
        self.assertEqual((got["query"], got["tags__id__all"], got["correspondent__id"], got["created__date__gte"], got["page"]),
                         ("tax", 3, 4, "2020-01-02", 1))
        self.assertNotIn("ordering", got)
        self.assertEqual(documents.list_params(order="best")["ordering"], "-created")
        for bad in ({"order": "x"}, {"start": "yesterday"}):
            with self.assertRaises(ValueError):
                documents.list_params(**bad)

    def test_only_known_fields_change(self):
        got = documents.changes({"title": " New ", "created": "2020-01-02", "doctype": None, "tags": [1, 2]})
        self.assertEqual(got, {"title": "New", "created": "2020-01-02", "document_type": None, "tags": [1, 2]})
        for bad in ({"owner": 1}, {"tags": ["1"]}, {"correspondent": True}, {"title": " "}):
            with self.assertRaises(ValueError):
                documents.changes(bad)

    def test_text_from_paperless_is_plain(self):
        self.assertEqual(documents.snippet({"highlights": "a <b>bold</b>\n &amp; b"}), "a bold & b")
        self.assertIsNone(documents.snippet(None))
        self.assertEqual(documents.safe_filename('../..\\x/.hid"den.pdf'), "hidden.pdf")
        self.assertNotIn("text/html", documents.INLINE)
        self.assertNotIn("image/svg+xml", documents.INLINE)

    def test_no_postponed_annotations(self):
        with open(documents.__file__, encoding="utf-8") as fh:
            self.assertNotIn("from __future__ import annotations", fh.read())


class NameDates(unittest.TestCase):
    def test_date_in_name(self):
        today = dt.date(2026, 12, 5)
        for name, want in (("PayStub20261114.pdf", "2026-11-14"), ("statement 2026-01-01_2026-01-31.pdf", "2026-01-31"),
                           ("scan_2025_03_07", "2025-03-07"), ("PayStub20261341.pdf", None), ("acct 120261114.pdf", None),
                           ("2026-11_14.pdf", None), ("plan 20991231.pdf", None), ("notes.pdf", None), (None, None)):
            self.assertEqual(documents.date_in_name(name, today), want, name)


if __name__ == "__main__":
    unittest.main()
