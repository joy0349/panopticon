"""Amazon order history importer and router classification, with small synthetic archives."""
import os
import sys
import tempfile
import unittest
import zipfile

for d in ("importers", "router"):
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", d))
import amazon  # noqa: E402

try:
    import router
except ImportError:  # psycopg is only installed on the server
    router = None

NEW = ('"Order ID","Order Date","Currency","Unit Price","Unit Price Tax","Shipping Charge","Total Owed","Product Name","Quantity","ASIN","Order Status","Website"\n'
       '"111-1","2024-03-05T14:00:00Z","USD","10.00","0.80","0","$21.60","USB cable, 2 m","2","B00TEST001","Closed","Amazon.com"\n'
       '"111-1","2024-03-05T14:00:00Z","USD","5.50","0.40","0","5.90","Sticky notes","1","B00TEST002","Closed","Amazon.com"\n'
       '"111-2","not a date","USD","1","0","0","1","Bad date","1","B00TEST003","Closed","Amazon.com"\n'
       '"","2024-03-05","USD","1","0","0","1","No order id","1","B00TEST004","Closed","Amazon.com"\n')
OLD = ("Order Date,Order ID,Title,Category,ASIN/ISBN,Quantity,Purchase Price Per Unit,Item Total\n"
       "03/07/24,222-9,Desk lamp,Home,b00test005,1,$30.00,\"$32.40\"\n")
CARDS = "Card number,Holder\n4111111111111111,Someone\n"


def build(tmp, members):
    path = os.path.join(tmp, "export.zip")
    with zipfile.ZipFile(path, "w") as z:
        for name, text in members.items():
            z.writestr(name, text)
    return path


def rows_of(path, name="export.zip"):
    units = list(amazon.export(path, name))
    return {label: [r for _, r in parse()] for label, parse in units if label}, [p for label, p in units if label is None]


class Amazon(unittest.TestCase):
    def test_new_format_zip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = build(tmp, {"Retail.OrderHistory.1/Retail.OrderHistory.1.csv": NEW,
                               "Retail.CartItems/cards.csv": CARDS, "Retail.OrderHistory.2/Refunds.csv": "a,b\n1,2\n"})
            units, note = rows_of(path)
        rows = units["Retail.OrderHistory.1.csv"]
        self.assertEqual(len(rows), 2)  # bad date and missing order id skipped
        cable, notes = rows
        self.assertEqual((cable["order_id"], cable["title"], cable["qty"], str(cable["total"]), cable["asin"], cable["source"]),
                         ("111-1", "USB cable, 2 m", 2, "21.60", "B00TEST001", "amazon"))
        self.assertEqual(str(notes["unit_price"]), "5.50")
        self.assertIn("not imported", note[0])
        # nothing from the cards file ever appears
        self.assertNotIn("4111", repr(units))

    def test_old_report_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "report.csv")
            open(path, "w", encoding="utf-8").write(OLD)
            units, _ = rows_of(path, "report.csv")
        (row,) = units["report.csv"]
        self.assertEqual((row["order_id"], row["title"], str(row["total"]), row["asin"], row["category"]),
                         ("222-9", "Desk lamp", "32.40", "B00TEST005", "Home"))
        self.assertEqual((row["ts"].year, row["ts"].month, row["ts"].day), (2024, 3, 7))

    def test_dedupe_is_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = build(tmp, {"Retail.OrderHistory.1.csv": NEW})
            a, _ = rows_of(path)
            b, _ = rows_of(path)
        self.assertEqual([r["dedupe"] for r in a["Retail.OrderHistory.1.csv"]], [r["dedupe"] for r in b["Retail.OrderHistory.1.csv"]])
        self.assertEqual(len({r["dedupe"] for r in a["Retail.OrderHistory.1.csv"]}), 2)

    def test_not_an_amazon_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = build(tmp, {"other.csv": "a,b\n1,2\n"})
            with self.assertRaises(ValueError):
                list(amazon.export(path, "x.zip"))
            plain = os.path.join(tmp, "x.csv")
            open(plain, "w").write("a,b\n1,2\n")
            with self.assertRaises(ValueError):
                list(amazon.export(plain, "x.csv"))

    def test_money(self):
        self.assertEqual(str(amazon.money("$1,234.50")), "1234.50")
        self.assertIsNone(amazon.money("n/a"))
        self.assertIsNone(amazon.money(""))

    @unittest.skipIf(router is None, "router needs psycopg")
    def test_router_classifies_and_keeps_others(self):
        with tempfile.TemporaryDirectory() as tmp:
            zpath = build(tmp, {"Retail.OrderHistory.1/Retail.OrderHistory.1.csv": NEW})
            self.assertEqual(router.classify(__import__("pathlib").Path(zpath)), "amazon")
            csvp = __import__("pathlib").Path(tmp, "Order History.csv")
            csvp.write_text(OLD)
            self.assertEqual(router.classify(csvp), "amazon")
            other = __import__("pathlib").Path(tmp, "other.csv")
            other.write_text("a,b\n1,2\n")
            self.assertEqual(router.classify(other), "csv-unknown")
            sub = __import__("pathlib").Path(tmp, "t")
            sub.mkdir()
            tk = build(str(sub), {"Takeout/archive_browser.html": "x", "Takeout/Retail.OrderHistory.csv": NEW})
            self.assertEqual(router.classify(__import__("pathlib").Path(tk)), "google-takeout")


if __name__ == "__main__":
    unittest.main()
