"""What the Ask model may do: six tools, each a fixed, checked operation. The model never gets a
connection of its own.

* sql      read-only queries. Postgres runs as the login role panopticon_ask, which can read only the
           curated `ask` views (see schema.sql), inside a read-only transaction with a time limit.
           DuckDB (bank, photos, Proton mail summaries) is opened read-only with outside access switched off
           and its settings locked, so a query cannot read other files or reach the network.
* search   the word and meaning searches of ask.Search; records come back numbered for citing.
* read     the whole text of one record found by search.
* person, day, describe   small lookups over the same views.

Results are data: records are often other people's words. The caller tells the model so, and the page
shows them as plain text."""
import datetime as dt
import decimal
import json
import os
import re
import threading

SOURCES = ("messages", "email", "calendar", "tasks", "watching", "chats", "web", "documents", "money", "places")
ROW_CAP = 200          # rows kept per query (shown on the page)
TEXT_CAP = 4000        # characters of any one result given to the model
CELL_CAP = 140         # characters of one value given to the model
SQL_SECONDS = 20
DUCK_DIRS = [d for d in os.environ.get("ASK_DUCK_DIRS", "/srv/local/silver/,/srv/local/gold/").split(",") if d]
# person_activity_daily is left out on purpose: its person_id comes from dbt's own identity list, not Postgres people.id
DUCK_TABLES = ("silver_transactions", "silver_emails", "silver_photos", "transactions_categorized", "monthly_cashflow",
               "spend_by_category", "daily_life_summary", "communication_volume", "top_email_correspondents", "photo_places_daily")
DUCK_NOTES = {
    "silver_transactions": "Bank transactions. amount < 0 is money out. Spending = amount < 0 and not is_transfer and not is_investment.",
    "transactions_categorized": "silver_transactions plus category. Use this for spending by category.",
    "silver_emails": "PROTON mail headers only (no bodies; use search/read for text). Gmail and Outlook files are the postgres view ask.emails: all mail = both. direction: received | sent.",
    "communication_volume": "Proton mail per day and direction only (not Gmail).",
    "daily_life_summary": "Per day: photos, Proton mail counts and bank spending (mail is Proton only, not Gmail).",
    "top_email_correspondents": "Most frequent Proton mail correspondents (not Gmail).",
    "silver_photos": "One row per photo or video in Immich with city, country and local_date.",
}

SELECT = re.compile(r"\s*(select|with|values|table)\b", re.IGNORECASE)

TOOLS = [
    {"type": "function", "function": {
        "name": "describe",
        "description": "List the queryable views/tables, or the columns of one (name like ask.messages or silver_transactions).",
        "parameters": {"type": "object", "properties": {"name": {"type": "string"}}}}},
    {"type": "function", "function": {
        "name": "sql",
        "description": "Run one read-only SELECT. db=postgres: the ask.* views (texts, mail, calendar, tasks, daily numbers, visits, health, watching, web, AI chats, receipts...). "
                       "db=duckdb: bank transactions, photos, spending by category. Use it for counts, totals, averages, trends. At most 200 rows come back.",
        "parameters": {"type": "object", "required": ["db", "query"], "properties": {
            "db": {"enum": ["postgres", "duckdb"]}, "query": {"type": "string"}}}}},
    {"type": "function", "function": {
        "name": "search",
        "description": "Find records by word and by meaning. words = literal terms likely to appear; query = one plain sentence of what is wanted; "
                       "people = names; from/to = YYYY-MM-DD. sources: " + ", ".join(SOURCES) + " (default messages, email, calendar). Returns numbered records [r1]...",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"}, "words": {"type": "array", "items": {"type": "string"}, "maxItems": 6},
            "people": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
            "from": {"type": "string"}, "to": {"type": "string"},
            "sources": {"type": "array", "items": {"enum": list(SOURCES)}}}}}},
    {"type": "function", "function": {
        "name": "read",
        "description": "The whole text of a search record marked (readable), by its id, e.g. r3.",
        "parameters": {"type": "object", "required": ["ref"], "properties": {"ref": {"type": "string"}}}}},
    {"type": "function", "function": {
        "name": "person",
        "description": "Who someone is in the people list: ids and how much contact there is (name or part of it).",
        "parameters": {"type": "object", "required": ["name"], "properties": {"name": {"type": "string"}}}}},
    {"type": "function", "function": {
        "name": "day",
        "description": "Everything on one date (YYYY-MM-DD): messages, mail, calls, events, tasks, places, watching, daily numbers, weather.",
        "parameters": {"type": "object", "required": ["date"], "properties": {"date": {"type": "string"}}}}},
]


def plain(v):
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (dt.datetime, dt.date, dt.time)):
        return v.isoformat()
    if isinstance(v, (list, tuple, dict)):
        return json.loads(json.dumps(v, default=str))
    return str(v)


def shown(v) -> str:
    text = "" if v is None else (f"{v:.4g}" if isinstance(v, float) and abs(v) < 1e6 else str(v))
    text = " ".join(text.split())
    return text if len(text) <= CELL_CAP else text[:CELL_CAP] + "…"


def table_text(columns: list[str], rows: list[list], total: int | None, truncated: bool) -> str:
    """A compact table for the model, cut to TEXT_CAP characters."""
    lines = [" | ".join(columns)]
    used = len(lines[0])
    kept = 0
    for row in rows:
        line = " | ".join(shown(v) for v in row)
        if used + len(line) + 1 > TEXT_CAP:
            break
        lines.append(line)
        used += len(line) + 1
        kept += 1
    note = ""
    if kept < len(rows) or truncated:
        note = f"\n… showing {kept} of {total if total is not None and not truncated else 'more than ' + str(len(rows))} rows; aggregate or narrow the query to see the rest."
    return "\n".join(lines) + note


def one_line(exc: Exception) -> str:
    return " ".join(str(exc).split("\n")[0].split())[:300]


class Tools:
    """The tools for one turn. Records and queries it produces are kept to be cited as [r1] and [q1]."""

    def __init__(self, search_cls, pg_dsn: str, ask_dsn: str | None, gold_db: str, username: str):
        self.search_cls, self.pg_dsn, self.ask_dsn, self.gold_db, self.username = search_cls, pg_dsn, ask_dsn, gold_db, username
        self.records: dict[str, dict] = {}   # "r1" -> record
        self.queries: dict[str, dict] = {}   # "q1" -> {"db", "query", "columns", "rows", "truncated"}
        self._seen: dict[tuple, str] = {}
        self._reader = None

    def schemas(self) -> list[dict]:
        return TOOLS

    def close(self) -> None:
        if self._reader is not None:
            try:
                self._reader.conn.close()
            except Exception:  # noqa: BLE001
                pass
            self._reader = None

    # ---------- dispatch ----------
    def call(self, name: str, args: dict) -> dict:
        """{"text": what the model reads, "ok": bool, "summary": one line for the page, "detail": what the page may expand}."""
        fn = {"describe": self.describe, "sql": self.sql, "search": self.search, "read": self.read,
              "person": self.person, "day": self.day}.get(name)
        if fn is None:
            return {"ok": False, "text": f"error: there is no tool called {name!r}; use one of describe, sql, search, read, person, day", "summary": "unknown tool"}
        try:
            return fn(**args)
        except TypeError:
            return {"ok": False, "text": f"error: wrong arguments for {name}", "summary": "wrong arguments"}
        except Exception as exc:  # noqa: BLE001  the type only: a message could quote a record
            return {"ok": False, "text": f"error: {name} failed ({type(exc).__name__})", "summary": f"failed ({type(exc).__name__})"}

    # ---------- Postgres ----------
    def _pg_rows(self, sql: str, params=None, limit: int = ROW_CAP):
        if not self.ask_dsn:
            raise RuntimeError("SQL access is not set up (ASK_PG_DSN)")
        import psycopg

        with psycopg.connect(self.ask_dsn, connect_timeout=10) as conn:
            conn.read_only = True
            conn.execute(f"set local statement_timeout = '{SQL_SECONDS}s'")
            cur = conn.execute(f"select * from ({sql}) as q limit {int(limit) + 1}", params)
            columns = [d.name for d in cur.description]
            rows = [[plain(v) for v in r] for r in cur.fetchall()]
        return columns, rows[:limit], len(rows) > limit

    # ---------- DuckDB ----------
    def _duck_rows(self, sql: str, limit: int = ROW_CAP):
        import duckdb

        con = duckdb.connect(self.gold_db, read_only=True)
        timer = threading.Timer(SQL_SECONDS, con.interrupt)
        try:
            # fail closed: if any of this cannot be set, nothing runs
            allowed = [d for d in DUCK_DIRS]
            con.execute("SET allowed_directories = " + json.dumps(allowed).replace('"', "'"))
            con.execute("SET enable_external_access = false")
            con.execute("SET autoinstall_known_extensions = false")
            con.execute("SET autoload_known_extensions = false")
            con.execute("SET memory_limit = '1GB'")
            con.execute("SET threads = 2")
            con.execute("SET lock_configuration = true")
            timer.start()
            cur = con.execute(f"select * from ({sql}) as q limit {int(limit) + 1}")
            columns = [d[0] for d in cur.description]
            rows = [[plain(v) for v in r] for r in cur.fetchall()]
        finally:
            timer.cancel()
            con.close()
        return columns, rows[:limit], len(rows) > limit

    # ---------- tools ----------
    def sql(self, db: str = "postgres", query: str = "") -> dict:
        query = (query or "").strip().rstrip(";").strip()
        if db not in ("postgres", "duckdb"):
            return {"ok": False, "text": "error: db must be postgres or duckdb", "summary": "bad db"}
        if not query or not SELECT.match(query) or ";" in query:
            return {"ok": False, "text": "error: send one SELECT (or WITH ... SELECT) statement without semicolons", "summary": "not a single SELECT"}
        try:
            columns, rows, more = (self._pg_rows if db == "postgres" else self._duck_rows)(query)
        except RuntimeError as exc:
            return {"ok": False, "text": f"error: {exc}", "summary": str(exc)[:80]}
        except Exception as exc:  # noqa: BLE001
            if type(exc).__module__.split(".")[0] in ("psycopg", "duckdb", "_duckdb"):  # database errors go back to the model to fix the query
                return {"ok": False, "text": f"error: {one_line(exc)}", "summary": "the database refused it", "detail": {"db": db, "query": query}}
            raise
        qid = f"q{len(self.queries) + 1}"
        self.queries[qid] = {"db": db, "query": query, "columns": columns, "rows": rows, "truncated": more}
        text = f"[{qid}] {len(rows)}{'+' if more else ''} rows\n" + table_text(columns, rows, len(rows), more)
        return {"ok": True, "text": text, "summary": f"{len(rows)}{'+' if more else ''} rows", "detail": {"id": qid, **self.queries[qid]}}

    def describe(self, name: str = "") -> dict:
        name = (name or "").strip().lower()
        short = name.removeprefix("ask.").removeprefix("duckdb:").removeprefix("postgres:")
        if not short:
            columns, rows, _ = self._pg_rows(
                "select c.relname as name, obj_description(c.oid, 'pg_class') as about from pg_class c "
                "join pg_namespace n on n.oid = c.relnamespace where n.nspname = 'ask' and c.relkind = 'v' order by 1")
            lines = [f"postgres ask.{r[0]}: {r[1] or ''}" for r in rows]
            lines += [f"duckdb {t}: {DUCK_NOTES.get(t, '')}".rstrip(": ") for t in DUCK_TABLES]
            text = "\n".join(lines)[:TEXT_CAP * 2]
            return {"ok": True, "text": text, "summary": f"{len(rows)} views, {len(DUCK_TABLES)} bank/photo/mail tables"}
        if short in DUCK_TABLES and not name.startswith("ask."):
            columns, rows, _ = self._duck_rows(f"select column_name, column_type from (describe select * from {short})")
            out = f"duckdb {short}: {DUCK_NOTES.get(short, '')}\n" + "\n".join(f"  {r[0]} {r[1]}" for r in rows)
            if any(r[0] == "local_date" for r in rows):
                _, span, _ = self._duck_rows(f"select min(local_date) as first_day, max(local_date) as last_day, count(*) as rows from {short}")
                out += f"\n  data runs {span[0][0]} to {span[0][1]}, {span[0][2]} rows"
            return {"ok": True, "text": out, "summary": f"{len(rows)} columns"}
        if not re.fullmatch(r"[a-z_]+", short):
            return {"ok": False, "text": "error: unknown name", "summary": "unknown name"}
        columns, rows, _ = self._pg_rows(
            "select a.attname as column, format_type(a.atttypid, a.atttypmod) as type, col_description(c.oid, a.attnum) as about, "
            "obj_description(c.oid, 'pg_class') as view_about from pg_attribute a join pg_class c on c.oid = a.attrelid "
            "join pg_namespace n on n.oid = c.relnamespace where n.nspname = 'ask' and c.relname = '" + short + "' "
            "and a.attnum > 0 and not a.attisdropped order by a.attnum")
        if not rows:
            return {"ok": False, "text": f"error: no view ask.{short}; call describe with no name to list them", "summary": "unknown view"}
        out = f"ask.{short}: {rows[0][3] or ''}\n" + "\n".join(f"  {r[0]} {r[1]}" + (f" — {r[2]}" if r[2] else "") for r in rows)
        return {"ok": True, "text": out[:TEXT_CAP * 2], "summary": f"{len(rows)} columns"}

    def person(self, name: str = "") -> dict:
        name = " ".join((name or "").split())[:60]
        if len(name) < 2:
            return {"ok": False, "text": "error: give a name", "summary": "no name"}
        like = "%" + name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        columns, rows, _ = self._pg_rows(
            "select id, name, is_self, phone_items, instagram_items, email_items, photo_items, first_ts::date as first_day, "
            "last_ts::date as last_day, recent_30, recent_90, recent_365 from ask.people where name ilike %s "
            "order by phone_items + instagram_items + 3 * email_items + 5 * photo_items desc limit 5", (like,), 5)
        if not rows:
            return {"ok": True, "text": f"nobody called {name!r} in the people list; try another spelling or part of the name", "summary": "nobody found"}
        return {"ok": True, "text": "person ids (use as person_id in ask.messages, ask.calls, ask.emails):\n" + table_text(columns, rows, len(rows), False),
                "summary": f"{len(rows)} found: " + ", ".join(str(r[1]) for r in rows[:3])}

    def day(self, date: str = "") -> dict:
        try:
            d = dt.date.fromisoformat((date or "")[:10])
        except ValueError:
            return {"ok": False, "text": "error: date must be YYYY-MM-DD", "summary": "bad date"}
        parts = []

        def add(title: str, sql: str, limit: int = 12):
            try:
                columns, rows, more = self._pg_rows(sql, {"d": d}, limit)
            except Exception as exc:  # noqa: BLE001
                parts.append(f"{title}: unavailable ({type(exc).__name__})")
                return
            if rows:
                parts.append(f"{title}:\n" + table_text(columns, rows, len(rows), more))

        add("texts", "select channel, direction, count(*) as n from ask.messages where local_date = %(d)s group by 1, 2 order by 3 desc")
        add("most texted", "select coalesce(p.name, m.contact, m.address) as person, count(*) as n from ask.messages m left join ask.people p on p.id = m.person_id "
                           "where m.local_date = %(d)s group by 1 order by 2 desc limit 5", 5)
        add("mail", "select direction, count(*) as n from ask.emails where local_date = %(d)s group by 1")
        add("calls", "select direction, count(*) as n, sum(duration_s) / 60 as minutes from ask.calls where local_date = %(d)s group by 1")
        add("calendar", "select summary, location, all_day from ask.calendar where local_date = %(d)s order by start_ts")
        add("tasks completed", "select title, project from ask.tasks where completed_date = %(d)s")
        add("places", "select place, hours from ask.visits where local_date = %(d)s order by start_ts")
        add("watched", "select coalesce(series || ': ', '') || title as title, watched_min from ask.watched where local_date = %(d)s")
        add("daily numbers", "select metric, value from ask.daily where day = %(d)s order by metric", 40)
        add("weather", "select high_f, low_f, rain_in, sun_h from ask.weather where local_date = %(d)s", 1)
        add("trip", "select start_day, end_day, places from ask.trips where %(d)s between start_day and end_day", 1)
        text = f"{d} ({d:%A})\n" + ("\n".join(parts) if parts else "nothing recorded")
        return {"ok": True, "text": text[:TEXT_CAP * 2], "summary": f"{d}: {len(parts)} kinds of record"}

    def search(self, query: str = "", words=None, people=None, sources=None, **span) -> dict:
        def strings(got, limit, length):
            got = got if isinstance(got, list) else ([got] if isinstance(got, str) else [])
            out = [" ".join(s.split())[:length] for s in got if isinstance(s, str)]
            return list(dict.fromkeys(s for s in out if len(s) >= 2))[:limit]

        def day(key):
            try:
                return dt.date.fromisoformat(str(span.get(key) or "")[:10])
            except ValueError:
                return None

        a, b = day("from"), day("to")
        if a and b and b < a:
            a, b = b, a
        plan = {"words": strings(words, 6, 40), "people": strings(people, 3, 60), "from": a, "to": b,
                "sources": [s for s in strings(sources, 12, 20) if s in SOURCES] or ["messages", "email", "calendar"], "measures": []}
        question = " ".join((query or " ".join(plan["words"] + plan["people"])).split())[:300]
        if not (plan["words"] or plan["people"] or question):
            return {"ok": False, "text": "error: give words, a person or a query", "summary": "nothing to search for"}
        searcher = self.search_cls(plan, self.pg_dsn, self.gold_db, self.username, question)
        try:
            found = searcher.run()
            notes = searcher.notes
        finally:
            searcher.conn.close()
        lines, shown_ids, used = [], [], 0
        for record in found:
            key = (record["kind"], record.get("when"), record.get("title"), record.get("text"))
            rid = self._seen.get(key)
            if rid is None:
                rid = f"r{len(self.records) + 1}"
                self._seen[key] = rid
                self.records[rid] = {k: v for k, v in record.items() if k != "n"}
            line = f"[{rid}] " + " | ".join(p for p in (record["kind"], record.get("when"), record.get("title"), record.get("text")) if p)
            if record.get("ref"):
                line += " (readable)"
            if used + len(line) + 1 > TEXT_CAP:
                break
            lines.append(line)
            shown_ids.append(rid)
            used += len(line) + 1
        head = f"{len(shown_ids)} records" + (f" (of {len(found)}; narrow the search for the rest)" if len(shown_ids) < len(found) else "")
        if notes:
            head += "; notes: " + "; ".join(notes)
        if not shown_ids:
            return {"ok": True, "text": "nothing found" + (f" ({'; '.join(notes)})" if notes else "") + ". Try other words, a wider span, or another source.",
                    "summary": "nothing found", "detail": {"plan": {k: (v.isoformat() if isinstance(v, dt.date) else v) for k, v in plan.items()}}}
        return {"ok": True, "text": head + "\n" + "\n".join(lines), "summary": f"{len(shown_ids)} records",
                "detail": {"plan": {k: (v.isoformat() if isinstance(v, dt.date) else v) for k, v in plan.items()}, "records": shown_ids}}

    def read(self, ref: str = "") -> dict:
        ref = (ref or "").strip().strip("[]")
        if re.fullmatch(r"r\d+", ref):  # a search record by its id; the raw reference is kept out of the model's way
            record = self.records.get(ref)
            if record is None:
                return {"ok": False, "text": f"error: there is no record {ref} in this conversation turn; use an id from a search result", "summary": "no such record"}
            if not record.get("ref"):
                return {"ok": False, "text": f"error: {ref} has no more text than the search showed", "summary": "nothing more to read"}
            ref = record["ref"]
        if ":" not in ref:
            return {"ok": False, "text": "error: give the id of a search record, like r3", "summary": "bad reference"}
        if self._reader is None:
            plan = {"words": [], "people": [], "from": None, "to": None, "sources": [], "measures": []}
            self._reader = self.search_cls(plan, self.pg_dsn, self.gold_db, self.username, "")
        text = self._reader.full(ref)
        if not text:
            return {"ok": False, "text": "error: that record could not be found (it may have been removed)", "summary": "not found"}
        text = text[:TEXT_CAP * 2]
        return {"ok": True, "text": text, "summary": f"{len(text):,} characters", "detail": {"ref": ref, "text": text}}
