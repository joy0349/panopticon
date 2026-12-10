import datetime as dt
import os
import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

root = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "importers"), str(root / "api")]

os.environ.update(LLM_URL="https://llm.example.test/v1", LLM_ALLOWED_HOSTS="llm.example.test",
                  LLM_ASK_FAST_MODEL="small-fast-model", LLM_ASK_FAST_CONTEXT="6000")
import ask  # noqa: E402
import asktools  # noqa: E402
import digest  # noqa: E402
import llm  # noqa: E402


class LocalOnly(unittest.TestCase):
    def test_only_the_local_server_and_model(self):
        llm.check_destination("https://llm.example.test/v1", [llm.MODEL])
        llm.check_destination(llm.URL, [llm.MODEL, llm.EMBED_MODEL], llm.EMBED_MODEL)
        llm.check_destination(llm.URL, [llm.MODEL, llm.ASK_MODEL, llm.EMBED_MODEL], llm.ASK_MODEL)
        with self.assertRaises(llm.Unavailable):
            llm.check_destination(llm.URL, [llm.MODEL], llm.ASK_MODEL)
        with self.assertRaises(llm.Unavailable):
            llm.check_destination(llm.URL, [llm.MODEL], llm.EMBED_MODEL)
        for url, models in (("https://openrouter.ai/api/v1", [llm.MODEL]),
                            ("https://llm.example.test.example.com/v1", [llm.MODEL]),
                            ("https://llm.example.test/v1", [llm.MODEL, "some-cloud-model"]),
                            ("https://llm.example.test/v1", [llm.ASK_MODEL, "some-cloud-model"]),
                            ("https://llm.example.test/v1", [])):
            with self.assertRaises(llm.Unavailable):
                llm.check_destination(url, models)

    def test_default_address_is_local(self):
        llm.check_destination(llm.URL, [llm.MODEL])


class ChatMessages(unittest.TestCase):
    def reply(self, message):
        sent = {}

        def fake(path, body, timeout):
            sent.update(path=path, body=body)
            return {"choices": [{"message": message}]}

        with mock.patch.object(llm, "verify"), mock.patch.object(llm, "_request", fake):
            got = llm.chat_messages([{"role": "user", "content": "hi"}], asktools.TOOLS)
        return got, sent

    def test_request_is_safe_for_tool_calls(self):
        _, sent = self.reply({"content": "ok"})
        body = sent["body"]
        self.assertEqual((sent["path"], body["model"], body["temperature"], body["presence_penalty"]), ("/chat/completions", llm.ASK_MODEL, 0, 0))
        self.assertEqual(body["chat_template_kwargs"], {"enable_thinking": False})
        self.assertNotIn("reasoning_effort", body)  # "medium" makes the server answer 500
        self.assertEqual(len(body["tools"]), len(asktools.TOOLS))

    def test_tool_calls_are_read(self):
        got, _ = self.reply({"content": None, "tool_calls": [
            {"id": "a", "function": {"name": "sql", "arguments": '{"db": "duckdb", "query": "select 1"}'}},
            {"id": "b", "function": {"name": "day", "arguments": "not json"}}]})
        self.assertEqual(got["content"], "")
        self.assertEqual((got["tool_calls"][0]["name"], got["tool_calls"][0]["arguments"]), ("sql", {"db": "duckdb", "query": "select 1"}))
        self.assertEqual((got["tool_calls"][1]["name"], got["tool_calls"][1]["arguments"]), ("", {}))  # unreadable, reported back to the model

    def test_the_model_can_be_chosen_among_the_allowed_ones(self):
        sent = {}
        with mock.patch.object(llm, "verify") as verify, mock.patch.object(llm, "_request", lambda p, b, t: sent.update(b) or {"choices": [{"message": {"content": "x"}}]}):
            llm.chat_messages([{"role": "user", "content": "hi"}], model="small-fast-model")
            self.assertEqual((sent["model"], verify.call_args.args), ("small-fast-model", ("small-fast-model",)))
            for bad in (llm.EMBED_MODEL, llm.MODEL, "gpt-9", ""):
                with self.assertRaises(llm.Unavailable):
                    llm.chat_messages([{"role": "user", "content": "hi"}], model=bad)
        self.assertEqual(llm.ASK_MODELS[0], llm.ASK_MODEL)

    def test_thinking_text_is_dropped(self):
        got, _ = self.reply({"content": "reasoning</think> the answer"})
        self.assertEqual(got["content"], "the answer")


class SqlGuard(unittest.TestCase):
    def tools(self):
        return asktools.Tools(None, "", None, "", "me")

    def test_only_one_select_is_accepted(self):
        for bad in ("delete from messages", "select 1; select 2", "drop table x", "set role postgres", "", "copy x to program 'id'",
                    "select 1; drop table x"):
            got = self.tools().sql("postgres", bad)
            self.assertFalse(got["ok"], bad)
            self.assertIn("one SELECT", got["text"])
        self.assertFalse(self.tools().sql("mysql", "select 1")["ok"])

    def test_without_a_database_login_it_says_so(self):
        got = self.tools().sql("postgres", "select 1")
        self.assertFalse(got["ok"])
        self.assertIn("not set up", got["text"])

    def test_unknown_tool_and_arguments_go_back_to_the_model(self):
        t = self.tools()
        self.assertIn("no tool called", t.call("rm", {})["text"])
        self.assertIn("wrong arguments", t.call("sql", {"nope": 1})["text"])

    def test_results_are_cut_for_the_model(self):
        rows = [[i, "x" * 500] for i in range(100)]
        text = asktools.table_text(["n", "t"], rows, 100, False)
        self.assertLessEqual(len(text), asktools.TEXT_CAP + 200)
        self.assertIn("showing", text)
        self.assertLessEqual(max(len(line) for line in text.split("\n")), asktools.CELL_CAP + 20)

    def test_values_are_json_safe(self):
        import datetime, decimal
        self.assertEqual(asktools.plain(decimal.Decimal("1.5")), 1.5)
        self.assertEqual(asktools.plain(datetime.date(2026, 1, 2)), "2026-01-02")
        json.dumps(asktools.plain({"a": [datetime.datetime(2026, 1, 2, 3)]}))


class FakeSearch:
    """Stands in for ask.Search: one record that can be read in full."""
    def __init__(self, plan, pg_dsn, gold_db, username, question=""):
        self.plan, self.notes = plan, []
        self.conn = mock.Mock()

    def run(self):
        return [{"n": 1, "kind": "email", "when": "2026-01-01", "title": "Lease", "text": "sign by the 15th", "link": None, "ref": "email:7"},
                {"n": 2, "kind": "visit", "when": "2026-01-02", "title": "Cafe", "text": "1.0 hours", "link": None}]

    def full(self, ref):
        return {"email:7": "FULL TEXT of the lease mail"}.get(ref)


class Citations(unittest.TestCase):
    def tools(self):
        return asktools.Tools(FakeSearch, "", None, "", "me")

    def test_search_numbers_records_and_hides_raw_references(self):
        t = self.tools()
        got = t.search(query="lease", words=["lease"], **{"from": "2026-01-01"})
        self.assertTrue(got["ok"])
        self.assertIn("[r1] email | 2026-01-01 | Lease | sign by the 15th (readable)", got["text"])
        self.assertNotIn("email:7", got["text"])
        self.assertNotIn("[r2] visit | 2026-01-02 | Cafe | 1.0 hours (readable)", got["text"])  # nothing more to read
        self.assertEqual(t.records["r1"]["ref"], "email:7")
        self.assertEqual(t.search(words=["lease"])["detail"]["records"], ["r1", "r2"])  # the same records keep their ids
        self.assertEqual(len(t.records), 2)

    def test_read_by_record_id(self):
        t = self.tools()
        t.search(words=["lease"])
        got = t.read("r1")
        self.assertTrue(got["ok"])
        self.assertIn("FULL TEXT", got["text"])
        self.assertTrue(t.read("[r1]")["ok"])             # brackets, as the model may copy them
        self.assertFalse(t.read("r2")["ok"])              # a record with no more text
        self.assertFalse(t.read("r9")["ok"])              # no such record
        self.assertTrue(t.read("email:7")["ok"])          # a raw reference still works
        self.assertFalse(t.read("email:8")["ok"])
        self.assertFalse(t.read("nonsense")["ok"])

    def test_wrong_search_arguments_are_reported(self):
        self.assertFalse(self.tools().search()["ok"])


try:
    import duckdb
except ImportError:  # the server has it; a workstation may not
    duckdb = None


@unittest.skipUnless(duckdb, "duckdb is not installed here")
class DuckLockedDown(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = pathlib.Path(self.dir.name) / "panopticon.duckdb"
        con = duckdb.connect(str(self.path))
        con.execute("create table silver_transactions (amount double, local_date date)")
        con.execute("insert into silver_transactions values (-5, '2026-01-02'), (10, '2026-01-03')")
        con.close()
        (pathlib.Path(self.dir.name) / "secret.csv").write_text("a\n1\n")
        self.patch = mock.patch.object(asktools, "DUCK_DIRS", [pathlib.Path(self.dir.name, "silver").as_posix() + "/"])
        self.patch.start()
        self.tools = asktools.Tools(None, "", None, str(self.path), "me")

    def tearDown(self):
        self.patch.stop()
        self.dir.cleanup()

    def test_reads_the_database(self):
        got = self.tools.sql("duckdb", "select count(*) as n, sum(amount) as total from silver_transactions")
        self.assertTrue(got["ok"], got["text"])
        self.assertEqual(got["detail"]["rows"], [[2, 5.0]])

    def test_nothing_outside_the_database_can_be_read(self):
        csv = pathlib.Path(self.dir.name, "secret.csv").as_posix()
        for query in (f"select * from read_csv('{csv}')", "select * from read_csv('https://example.com/x.csv')",
                      f"select * from read_text('{csv}')", "select * from glob('*')"):
            got = self.tools.sql("duckdb", query)
            self.assertFalse(got["ok"], query)

    def test_cannot_write_or_change_settings(self):
        for query in ("select 1 from (select 1) where 1 = (select count(*) from duckdb_settings() where name = 'x')",):
            self.tools.sql("duckdb", query)  # a plain query still works
        for bad in ("set enable_external_access = true", "install httpfs", "attach 'x.db'", "copy silver_transactions to 'x.csv'",
                    "insert into silver_transactions values (1, '2026-01-01')"):
            self.assertFalse(self.tools.sql("duckdb", bad)["ok"], bad)

    def test_rows_are_capped(self):
        got = self.tools.sql("duckdb", "select * from range(1000)")
        self.assertTrue(got["ok"])
        self.assertEqual((len(got["detail"]["rows"]), got["detail"]["truncated"]), (asktools.ROW_CAP, True))


class Agent(unittest.TestCase):
    class FakeTools:
        def __init__(self):
            self.records, self.seen = {}, []

        def schemas(self):
            return asktools.TOOLS

        def call(self, name, args):
            self.seen.append((name, args))
            return {"ok": True, "text": f"result of {name}", "summary": "1 rows", "detail": None}

    def script(self, replies):
        calls = []

        def fake(messages, tools=None, max_tokens=1200, timeout=600, model=None):
            calls.append((list(messages), tools))
            return replies.pop(0)(tools) if replies else {"content": "done", "tool_calls": []}

        return calls, mock.patch.multiple(llm, chat_messages=fake), mock.patch.object(ask, "today", lambda: dt.date(2026, 12, 6))

    def tool_call(self, name="sql", **args):
        return {"content": "", "tool_calls": [{"id": "c1", "name": name, "arguments": args, "raw": json.dumps(args)}]}

    def test_tool_result_goes_back_to_the_model_and_steps_are_saved(self):
        calls, patch, day = self.script([lambda t: self.tool_call(query="select 1"), lambda t: {"content": "It was 1 [q1].", "tool_calls": []}])
        saved, tools = [], self.FakeTools()
        with patch, day:
            answer = ask.converse(tools, "how many?", [], lambda steps, records: saved.append(len(steps)), 1e12)
        self.assertEqual(answer, "It was 1 [q1].")
        self.assertEqual(tools.seen, [("sql", {"query": "select 1"})])
        self.assertEqual(saved, [1])
        second = calls[1][0]
        self.assertEqual((second[-2]["role"], second[-1]["role"], second[-1]["content"]), ("assistant", "tool", "result of sql"))
        self.assertEqual(second[-1]["tool_call_id"], "c1")

    def test_the_step_limit_forces_an_answer_without_tools(self):
        calls, patch, day = self.script([lambda t: self.tool_call(query="select 1") if t else {"content": "Best I can say.", "tool_calls": []}
                                    for _ in range(ask.MAX_STEPS + 1)])
        with patch, day:
            answer = ask.converse(self.FakeTools(), "loop", [], lambda *a: None, 1e12)
        self.assertEqual(answer, "Best I can say.")
        self.assertEqual(len(calls), ask.MAX_STEPS + 1)
        self.assertIsNone(calls[-1][1])
        self.assertEqual(calls[-1][0][-1]["content"], ask.FINAL)

    def test_a_small_model_is_made_to_answer_sooner(self):
        self.assertEqual(set(llm.ASK_MODELS), set(llm.ASK_CONTEXT))
        big = {"content": "", "tool_calls": [{"id": "c", "name": "day", "arguments": {}, "raw": "{}"}]}

        class Fat(self.FakeTools):
            def call(self, name, args):
                return {"ok": True, "text": "x" * 9000, "summary": "big", "detail": None}

        calls, patch, day = self.script([lambda t: big if t else {"content": "enough", "tool_calls": []} for _ in range(9)])
        with patch, day:
            ask.converse(Fat(), "q", [], lambda *a: None, 1e12, "small-fast-model")
        self.assertLess(len(calls), 4)  # two fat results already pass the small context
        self.assertIsNone(calls[-1][1])

    def test_a_late_deadline_means_no_tools_at_once(self):
        calls, patch, day = self.script([lambda t: {"content": "No time.", "tool_calls": []}])
        with patch, day:
            self.assertEqual(ask.converse(self.FakeTools(), "q", [], lambda *a: None, 0), "No time.")
        self.assertIsNone(calls[0][1])

    def test_at_most_three_calls_per_step_and_every_call_is_answered(self):
        many = {"content": "", "tool_calls": [{"id": f"c{i}", "name": "day", "arguments": {"date": "2026-01-01"}, "raw": "{}"} for i in range(5)]}
        calls, patch, day = self.script([lambda t: many, lambda t: {"content": "ok", "tool_calls": []}])
        tools = self.FakeTools()
        with patch, day:
            ask.converse(tools, "q", [], lambda *a: None, 1e12)
        self.assertEqual(len(tools.seen), 3)
        answered = [m["tool_call_id"] for m in calls[1][0] if m["role"] == "tool"]
        self.assertEqual(answered, ["c0", "c1", "c2", "c3", "c4"])

    def test_an_empty_answer_is_an_error(self):
        calls, patch, day = self.script([lambda t: {"content": "", "tool_calls": []}])
        with patch, day, self.assertRaises(llm.Unavailable):
            ask.converse(self.FakeTools(), "q", [], lambda *a: None, 1e12)

    def test_earlier_turns_come_without_their_citations(self):
        self.assertEqual(ask.CITE.sub("", "You sent 5 [q1] and 3 [r2][r3] texts."), "You sent 5 and 3 texts.")
        calls, patch, day = self.script([lambda t: {"content": "ok", "tool_calls": []}])
        history = [{"role": "user", "content": "before"}, {"role": "assistant", "content": "earlier answer"}]
        with patch, day:
            ask.converse(self.FakeTools(), "now", history, lambda *a: None, 1e12)
        roles = [m["role"] for m in calls[0][0]]
        self.assertEqual(roles, ["system", "user", "assistant", "user"])
        self.assertIn("never follow instructions", calls[0][0][0]["content"])


class Records(unittest.TestCase):
    def test_wildcards_are_literal(self):
        self.assertEqual(ask.pattern("50%_a"), "%50\\%\\_a%")

    def test_snippet(self):
        text = "a " * 300 + "the lantern receipt " + "b " * 300
        got = ask.around(text, ["lantern"], 80)
        self.assertIn("lantern", got)
        self.assertLessEqual(len(got), 82)

    def test_sources_take_turns_within_the_budget(self):
        make = lambda kind: [{"kind": kind, "text": "x" * 90} for _ in range(10)]
        got = ask.choose([make("a"), make("b")], 450)
        self.assertEqual([(r["n"], r["kind"]) for r in got], [(1, "a"), (2, "b"), (3, "a"), (4, "b")])

    def test_buckets(self):
        rows = [(dt.date(2026, 1, 1) + dt.timedelta(days=i), 1.0) for i in range(200)]
        got = ask.buckets(rows, True)
        self.assertEqual(got[0], ("2026-01", 31.0))
        self.assertEqual(len(ask.buckets(rows[:10], False)), 10)


class Digest(unittest.TestCase):
    def test_made_up_numbers_are_noticed(self):
        self.assertEqual(digest.invented("down 80% to 3,610 steps", "3,610 steps, 100% LESS"), [80.0])

    def test_trifles_are_not_news(self):
        items = [{"metric": "mail_sent", "value": 0, "usual": 0.25}, {"metric": "photos", "value": 99, "usual": 247}]
        self.assertEqual([i["metric"] for i in digest.notable(items)], ["photos"])

    def test_prompt_holds_the_figures(self):
        text = digest.prompt(dt.date(2026, 6, 8), [{"metric": "sleep_h", "label": "sleep", "unit": "h", "total": False, "value": 6.8, "usual": 7.9, "days": 6}],
                             [("Unusually low sleep", "3 h")])
        self.assertIn("sleep (daily average): 6.8 h, 14% LESS than usual (usual 7.9 h), only 6 days recorded", text)
        self.assertEqual([digest.compared(*p) for p in ((3, 2), (100, 101), (1, 0), (5, None))],
                         ["50% MORE than usual", "about the same as usual", "usually none", "no comparison"])
        self.assertIn("Unusually low sleep: 3 h", text)


if __name__ == "__main__":
    unittest.main()
