import contextlib
import pathlib
import sys
import types
import unittest
from unittest import mock

sys.path[:0] = [str(pathlib.Path(__file__).resolve().parents[1] / d) for d in ("api", "importers")]

import docread


class Db:
    def __init__(self):
        self.rows = {}

    def execute(self, sql, args=None):
        if sql.startswith("insert"):
            assert args[0] not in self.rows, "recorded twice"
            self.rows[args[0]] = args[1:]
        return types.SimpleNamespace(fetchall=lambda: [(k,) for k in self.rows])

    def transaction(self):
        return contextlib.nullcontext()


class Redate(unittest.TestCase):
    def test_once_per_document_across_pages(self):
        a = {"id": 1, "original_file_name": "PayStub20261114.pdf", "created": "2026-12-05"}
        b = {"id": 2, "original_file_name": "notes.pdf", "created": "2026-12-05"}
        pages = [{"results": [a], "next": "x"}, {"results": [a, b], "next": None}]
        db, sent = Db(), []
        with mock.patch.object(docread, "get", side_effect=pages * 2), \
                mock.patch.object(docread, "patch", lambda path, body: sent.append((path, body))):
            self.assertEqual((docread.redate(db), docread.redate(db)), (1, 0))
        self.assertEqual(sent, [("documents/1/", {"created": "2026-11-14"})])
        self.assertEqual(db.rows, {1: ("2026-12-05", "2026-11-14")})

class ModelDate(unittest.TestCase):
    def run_one(self, name="scan.pdf", tags=(), history=(), fields={"date": "2026-11-04"}):
        d = {"id": 7, "original_file_name": name, "title": name, "created": "2026-04-11", "tags": list(tags)}
        sent = []

        def get(path):
            return {"results": [{"id": 3}]} if path.startswith("tags/") else list(history)

        conn = mock.MagicMock()
        conn.execute.return_value.fetchone.return_value = None
        with mock.patch.object(docread, "get", get),                 mock.patch.object(docread, "patch", lambda path, body: sent.append(body) or {"modified": "m2"}):
            return docread.model_date(conn, 7, d, fields), sent

    def test_replaces_only_an_automatic_date(self):
        automatic = {"actor": None, "changes": {"created": ["a", "b"]}}
        self.assertEqual(self.run_one(history=[automatic]), ("m2", [{"created": "2026-11-04"}]))
        for kept in ({"name": "PayStub20260101.pdf"}, {"tags": [3]}, {"fields": None},
                     {"fields": {"date": "2026-04-11"}},
                     {"history": [{"actor": {"id": 2}, "changes": {"created": ["a", "b"]}}]}):
            self.assertEqual(self.run_one(**kept), (None, []), kept)


if __name__ == "__main__":
    unittest.main()
