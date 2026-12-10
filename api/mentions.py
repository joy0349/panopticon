"""Names of people inside message and mail bodies, and who they mean.

No model: a dictionary of every name and alias the People page knows is matched against the words of
messages (all channels) and mail (what you sent, and what people you have written to sent you). Only the hit is
stored (`mentions`); who it means is worked out when read, from `mention_rules` (your decisions) and the
dictionary as it is then, so a merge, a new alias or a decision applies to everything at once.

    full name that one person has       -> counted without asking
    a first name only one person has    -> proposed, one click
    a first name several people have    -> ranked candidates, you pick
    anything you rejected               -> never asked again (a rule is by words, not by message)

(No `from __future__ import annotations`: FastAPI must see the real `Request` type in register().)
"""
import datetime as dt
import hashlib
import math
import os
import re
import threading
import time

import people
from people import address_key, norm, usable

PG_DSN = os.environ.get("PG_DSN", "dbname=panopticon")
MAIL_PARTS = os.environ.get("MAIL_PARTS", "/srv/personal-data/bronze/proton-mail/parsed/part-*.parquet")
STALE_AFTER = 3600  # seconds; the people refresh starts a scan at most this often
BATCH = 4000
LONGEST = 4          # words in the longest name looked for
BODY = 20000         # characters of one body read
SNIPPET = 90         # characters kept each side of a hit
SAMPLES = 3
MAP_PAIRS = 1000     # the strongest pairs the connections map is given

# ordinary words that are also first names: only counted when written with a capital inside a sentence
COMMON = set("""will mark grace hope joy rose may june april august bill art pat jack frank grant sue ray rich dawn summer
autumn faith penny amber ivy lily daisy violet ruby pearl holly sandy major chase bob don jim rob van hunter dean drew
francis gene guy jay jean jo kit lee mike miles nick page pete randy rich rob rod sage tim tom victor wade wes ward""".split())
# never a name on their own: titles, articles, words a business name starts with
NOT_NAMES = set("""the and for with from this that mr mrs ms dr prof sir inc llc ltd new san los las our your my team support
customer service info admin sales mail email hello dear hi hey thanks thank best regards""".split())
# a name with one of these words is an organisation or a role, not a person
ORG_WORDS = set("""office institute university college school department dept services service support team group company corp inc llc
ltd bank store shop club center centre association foundation hospital clinic hotel airlines airline restaurant cafe
bookstore pharmacy insurance news newsletter alerts notifications billing orders admissions registrar housing library
union society committee council board agency studio""".split())
PERSONAL = 10   # messages on personal channels (texts, direct messages) that make a one-word name worth asking about
# bump when what is read changes: every message is read again at the next scan
RULES = 2
# an Instagram share (reel, post, link) is "<boilerplate naming the sender>, the link, the creator's caption":
# none of it is something you or they said about a person
SHARE = re.compile(r"^[^\n]*\n\s*https?://\S+")
CAPITAL = re.compile(r"^[A-Z\u00c0-\u00de]")
WORD = re.compile(r"[^\W_]+", re.UNICODE)
URL = re.compile(r"https?://\S+|www\.\S+|\S+@\S+")
QUOTE_LINE = re.compile(r"^\s*>")
REPLY_MARK = re.compile(r"^(?:on .{5,200} wrote:|-{2,}\s*(?:original message|forwarded message)|_{5,}|"
                        r"from:\s.{3,200}$|begin forwarded message)", re.IGNORECASE)


# ---------- the dictionary ----------
def name_forms(name: str) -> list[tuple[str, str]]:
    """[(key, kind)] one name can be found as: 'full' (two words or more), 'first' (its first word), 'single' (a one-word name)."""
    text = re.sub(r"\([^)]*\)|\"[^\"]*\"", " ", name or "")
    if text.count(",") == 1:  # "Nair, Priya"
        last, first = (x.strip() for x in text.split(","))
        text = f"{first} {last}"
    key = norm(text)
    words = key.split()
    if not usable(text) or "@" in text or not words or len(words) > 5 or any(w.isdigit() for w in words):
        return []
    if ORG_WORDS & set(words):
        return []
    if len(words) == 1 and len(key) <= 4 and text.strip().isupper():  # an abbreviation, not a name
        return []
    if len(words) == 1:
        return [(key, "single")] if wordlike(key) else []
    out = [(key, "full")]
    if wordlike(words[0]):
        out.append((words[0], "first"))
    return out


def wordlike(word: str) -> bool:
    return len(word) >= 3 and word.isalpha() and word not in NOT_NAMES


def build_index(names: dict[int, set[str]]) -> dict[str, dict[int, str]]:
    """key -> {person: kind}. `names`: person id -> every name and alias they go by."""
    index: dict[str, dict[int, str]] = {}
    for person, found in names.items():
        for name in found:
            for key, kind in name_forms(name):
                have = index.setdefault(key, {})
                # the strongest way a person is found under one key
                if person not in have or SCORE[kind] > SCORE[have[person]]:
                    have[person] = kind
    return index


SCORE = {"full": 4, "single": 2, "first": 1}


def keys_hash(index: dict) -> str:
    return hashlib.sha1(f"{RULES}\n".encode() + "\n".join(sorted(index)).encode()).hexdigest()


# ---------- finding names ----------
def clean_mail(body: str | None) -> str:
    """The new part of a mail: no quoted lines, nothing below a reply or forward marker, no addresses or links."""
    kept = []
    for line in (body or "")[:BODY * 2].splitlines():
        if REPLY_MARK.match(line.strip()):
            break
        if not QUOTE_LINE.match(line):
            kept.append(line)
    return URL.sub(" ", "\n".join(kept))[:BODY]


def clean_text(body: str | None) -> str:
    return URL.sub(" ", (body or "")[:BODY])


def find(text: str, index: dict) -> list[tuple[str, str, int, int]]:
    """[(key, as written, start, end)], longest name first at each place, no overlaps.
    A one-word name needs a capital letter; an ordinary word that is also a name also needs the middle of a sentence."""
    words = [(m.group(), m.start(), m.end()) for m in WORD.finditer(text)]
    out = []
    i = 0
    while i < len(words):
        hit = None
        for n in range(min(LONGEST, len(words) - i), 0, -1):
            chunk = words[i:i + n]
            key = " ".join(norm(w[0]) for w in chunk)
            if key not in index:
                continue
            if n == 1:
                word = chunk[0][0]
                if not CAPITAL.match(word):
                    continue
                if key in COMMON and starts_sentence(text, chunk[0][1]):
                    continue
            hit = (key, text[chunk[0][1]:chunk[-1][2]], chunk[0][1], chunk[-1][2], n)
            break
        if hit:
            out.append(hit[:4])
            i += hit[4]
        else:
            i += 1
    return out


def starts_sentence(text: str, at: int) -> bool:
    before = text[max(0, at - 3):at].rstrip(" \t")
    return not before or before[-1] in ".!?\n:\"'(-"


def snippet_of(text: str, start: int, end: int) -> str:
    a, b = max(0, start - SNIPPET), min(len(text), end + SNIPPET)
    return ("…" if a else "") + " ".join(text[a:b].split()) + ("…" if b < len(text) else "")


# ---------- what the dictionary is built from ----------
def dictionary(conn) -> tuple[dict, dict[int, str]]:
    """(index, person -> shown name): every active person with every name and alias."""
    names: dict[int, set[str]] = {}
    shown: dict[int, str] = {}
    for r in conn.execute(
            "select p.id, p.name from people p where not p.hidden and not p.is_self and exists "
            "(select 1 from person_identifiers i where i.person_id = p.id and i.items > 0)"):
        names.setdefault(r["id"], set()).add(r["name"])
        shown[r["id"]] = r["name"]
    for r in conn.execute("select i.person_id as id, n.name from person_names n join person_identifiers i "
                          "on i.kind = n.kind and i.value = n.value"):
        if r["id"] in names:
            names[r["id"]].add(r["name"])
    for r in conn.execute("select person_id as id, name from person_aliases"):
        if r["id"] in names:
            names[r["id"]].add(r["name"])
    return build_index(names), shown


# ---------- who it means ----------
def judge(key: str, with_person: int | None, index: dict, rules: dict) -> dict:
    """{status, persons, candidates}: status is confirmed | dismissed | auto | proposed | ambiguous | addressed.
    `persons`: who it is counted for; several when you said more than one person with these words was meant here."""
    rule = rules.get((key, with_person)) or rules.get((key, None))
    if rule:
        if rule["verdict"] == "person":
            return {"status": "confirmed", "persons": rule["persons"], "candidates": []}
        return {"status": "dismissed", "persons": [], "candidates": []}
    found = index.get(key, {})
    if not found:
        return {"status": "dismissed", "persons": [], "candidates": []}
    if with_person in found:  # the other side of the conversation: a greeting, a signature
        return {"status": "addressed", "persons": [], "candidates": []}
    cands = sorted(found)
    if len(cands) == 1:
        full = found[cands[0]] == "full"
        return {"status": "auto" if full else "proposed", "persons": cands if full else [], "candidates": cands}
    return {"status": "ambiguous", "persons": [], "candidates": cands}


def read_rules(conn) -> dict:
    """{(words, conversation person or None): {verdict, persons}}: one row a person in the table, one entry here."""
    out: dict = {}
    for r in conn.execute("select key, with_person, verdict, person_id from mention_rules order by id"):
        e = out.setdefault((r["key"], r["with_person"]), {"verdict": r["verdict"], "persons": []})
        if r["person_id"] is not None:
            e["persons"].append(r["person_id"])
    return out


def owners(conn) -> dict[str, int]:
    return {f"{r['kind']}:{r['value']}": r["person_id"] for r in conn.execute(
        "select kind, value, person_id from person_identifiers")}


def grouped(conn, index: dict, rules: dict) -> list[dict]:
    """One entry per (words, who it was said with): counts, and the judgement."""
    owner = owners(conn)
    by: dict[tuple, dict] = {}
    for r in conn.execute("select key, with_ident, direction, count(*) as n, max(ts) as last, min(ts) as first "
                          "from mentions group by 1, 2, 3"):
        who = owner.get(r["with_ident"]) if r["with_ident"] else None
        g = by.setdefault((r["key"], who), {"key": r["key"], "with": who, "in": 0, "out": 0, "last": r["last"], "first": r["first"]})
        g["out" if r["direction"] == "out" else "in"] += r["n"]
        g["last"], g["first"] = max(g["last"], r["last"]), min(g["first"], r["first"])
    out = []
    for g in by.values():
        g.update(judge(g["key"], g["with"], index, rules))
        if g["status"] != "addressed":
            g["n"] = g["in"] + g["out"]
            out.append(g)
    return out


def rank(group: dict, index: dict, weight: dict, together: dict) -> list[dict]:
    """Candidates for a group, best first. A person written to a lot, lately, who is already known from this
    conversation's names, comes first."""
    out = []
    for p in group["candidates"]:
        kind = index[group["key"]][p]
        w = weight.get(p, (0, 0, 0))
        know = together.get((group["with"], p), 0)
        score = SCORE[kind] + math.log1p(w[0]) + 1.5 * math.log1p(w[1]) + 4 * math.log1p(know)
        why = {"full": "full name", "single": "only name", "first": "first name"}[kind]
        if know:
            why += f", named {know}× in this conversation"
        out.append({"id": p, "score": round(score, 2), "reason": why})
    return sorted(out, key=lambda c: -c["score"])


def without(persons: list[int], person: int) -> list[int]:
    """Who a decision still names once `person` is taken out of it."""
    return [p for p in persons if p != person]


# ---------- scanning ----------
def thread_voices(conn) -> dict[str, str]:
    """Instagram thread -> the one name that wrote to the owner there (a group has none)."""
    out = {}
    for r in conn.execute("select address, array_agg(distinct contact) as who from messages where channel = 'instagram' "
                          "and direction = 'in' and contact is not null and contact <> '' group by 1"):
        if len(r["who"]) == 1:
            out[r["address"]] = r["who"][0]
    return out


def message_with(r: dict, voices: dict) -> str | None:
    if r["channel"] == "instagram":
        name = r["contact"] if r["direction"] == "in" else voices.get(r["address"])
        return f"ig_name:{name}" if name and usable(name) else None
    key = address_key(r["address"] or "")
    return f"{key[0]}:{key[1]}" if key else None


def hits(text: str, index: dict) -> list[tuple]:
    return [(key, shown, snippet_of(text, a, b)) for key, shown, a, b in find(text, index)]


def scan_messages(conn, index: dict, state: dict, voices: dict) -> int:
    found = 0
    while True:
        rows = conn.execute("select id, ts, channel, direction, address, contact, body from messages "
                            "where id > %s and body <> '' order by id limit %s", (state["messages_to"], BATCH)).fetchall()
        if not rows:
            return found
        batch = []
        for r in rows:
            if r["channel"] == "instagram" and SHARE.match(r["body"] or ""):
                continue
            text = clean_text(r["body"])
            for key, shown, snip in hits(text, index):
                batch.append(("message", str(r["id"]), key, r["ts"], "out" if r["direction"] == "out" else "in",
                              message_with(r, voices), shown, snip))
        store(conn, batch)
        found += len(batch)
        state["messages_to"] = rows[-1]["id"]
        save(conn, state)
        conn.commit()


def store(conn, rows: list[tuple]) -> None:
    if rows:
        with conn.cursor() as cur:
            cur.executemany("insert into mentions (src, rec, key, ts, direction, with_ident, shown, snippet) "
                            "values (%s, %s, %s, %s, %s, %s, %s, %s) on conflict do nothing", rows)


def save(conn, state: dict) -> None:
    conn.execute("insert into mention_state (id, keys_hash, messages_to, emails_to, proton_to, scanned_at) "
                 "values (true, %(keys_hash)s, %(messages_to)s, %(emails_to)s, %(proton_to)s, now()) "
                 "on conflict (id) do update set keys_hash = excluded.keys_hash, messages_to = excluded.messages_to, "
                 "emails_to = excluded.emails_to, proton_to = excluded.proton_to, scanned_at = now()", state)


def mail_hit(direction: str, sender: str | None, to: list, corresponded: set) -> tuple[bool, str | None]:
    """(is this mail worth reading, the other side). What you sent, and what people you have written to sent you."""
    if direction == "sent":
        first = next((a.lower() for a in to or [] if a), None)
        return True, f"email:{first}" if first and people.reachable("email", first) else None
    sender = (sender or "").lower()
    ok = sender in corresponded and people.reachable("email", sender)
    return ok, f"email:{sender}" if ok else None


def scan_emails(conn, index: dict, state: dict, corresponded: set) -> int:
    found = 0
    while True:
        rows = conn.execute("select id, message_id, ts, direction, from_addr, to_addrs, body from emails "
                            "where id > %s and not is_spam and not is_trash and body is not null and body <> '' "
                            "order by id limit %s", (state["emails_to"], BATCH // 2)).fetchall()
        if not rows:
            return found
        batch = []
        for r in rows:
            ok, with_ident = mail_hit(r["direction"], r["from_addr"], r["to_addrs"], corresponded)
            if not ok:
                continue
            text = clean_mail(r["body"])
            for key, shown, snip in hits(text, index):
                batch.append(("email", r["message_id"], key, r["ts"], "out" if r["direction"] == "sent" else "in",
                              with_ident, shown, snip))
        store(conn, batch)
        found += len(batch)
        state["emails_to"] = rows[-1]["id"]
        save(conn, state)
        conn.commit()


def scan_proton(conn, gold_db: str, index: dict, state: dict, corresponded: set) -> int | None:
    """Proton mail, bodies from the parsed parquet files. None when they cannot be read from here."""
    try:
        import duckdb

        con = duckdb.connect(gold_db, read_only=True)
        since = (state["proton_to"] or dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)) - dt.timedelta(days=3)
        try:
            rows = con.execute(
                "select e.message_id, e.timestamp_utc, e.direction, lower(e.from_addr), e.to_addrs, p.body_text "
                "from silver_emails e join read_parquet(?, union_by_name=true) p using (message_id) "
                "where not e.is_spam and not e.is_trash and e.timestamp_utc > ? order by e.timestamp_utc",
                [MAIL_PARTS, since.replace(tzinfo=None)]).fetchall()
        finally:
            con.close()
    except Exception as exc:
        print(f"mentions: proton mail not read: {type(exc).__name__}", flush=True)
        return None
    found, batch, newest = 0, [], state["proton_to"]
    for mid, ts, direction, sender, to, body in rows:
        ts = ts.replace(tzinfo=dt.timezone.utc)
        newest = ts if newest is None else max(newest, ts)
        ok, with_ident = mail_hit(direction, sender, to, corresponded)
        if not ok or not body:
            continue
        for key, shown, snip in hits(clean_mail(body), index):
            batch.append(("email", mid, key, ts, "out" if direction == "sent" else "in", with_ident, shown, snip))
        if len(batch) >= BATCH:
            store(conn, batch)
            found += len(batch)
            batch = []
    store(conn, batch)
    found += len(batch)
    state["proton_to"] = newest
    save(conn, state)
    conn.commit()
    return found


def scan(conn, gold_db: str) -> dict:
    """New messages and mail since the last scan; everything again when the set of names looked for changed."""
    index, _ = dictionary(conn)
    row = conn.execute("select keys_hash, messages_to, emails_to, proton_to from mention_state").fetchone()
    state = dict(row) if row else {"keys_hash": "", "messages_to": 0, "emails_to": 0, "proton_to": None}
    wanted = keys_hash(index)
    full = state["keys_hash"] != wanted
    if full:
        conn.execute("delete from mentions")
        state.update(keys_hash=wanted, messages_to=0, emails_to=0, proton_to=None)
        save(conn, state)
        conn.commit()
    corresponded = {a.lower() for r in people.mail_rows(conn, gold_db) if r[2] == "sent" for a in (r[5] or []) + (r[6] or []) if a}
    found = scan_messages(conn, index, state, thread_voices(conn))
    found += scan_emails(conn, index, state, corresponded)
    proton = scan_proton(conn, gold_db, index, state, corresponded)
    return {"found": found + (proton or 0), "full": full, "proton": proton is not None, "names": len(index)}


# ---------- routes ----------
def register(app, gold_db: str) -> None:
    import psycopg
    from fastapi import HTTPException, Request
    from psycopg.rows import dict_row
    from starlette.concurrency import run_in_threadpool

    state = {"running": False, "error": None, "tried": -1e9, "last": None}
    guard = threading.Lock()

    def pg():
        return psycopg.connect(PG_DSN, row_factory=dict_row)

    def run_scan() -> dict:
        try:
            with pg() as conn:
                result = scan(conn, gold_db)
            state["error"], state["last"] = None, result
            return result
        except Exception as exc:  # the message could quote a record: keep the type only
            state["error"] = type(exc).__name__
            print(f"mentions: scan failed: {type(exc).__name__}", flush=True)
            raise
        finally:
            state["running"] = False

    def start_scan(wait: bool = False, min_gap: float = 0) -> dict | None:
        with guard:
            if state["running"] or time.monotonic() - state["tried"] < min_gap:
                return None
            state["running"], state["tried"] = True, time.monotonic()
        if wait:
            return run_scan()
        threading.Thread(target=lambda: _quiet(run_scan), daemon=True).start()
        return None

    def _quiet(fn):
        try:
            fn()
        except Exception:
            pass

    app.state.start_mention_scan = start_scan

    def weights(conn) -> dict[int, tuple]:
        return {r["person_id"]: (r["n"], r["lately"], r["personal"]) for r in conn.execute(
            "select person_id, sum(items)::bigint as n, sum(recent_90)::bigint as lately, "
            "coalesce(sum(items) filter (where kind in ('phone', 'ig_name', 'discord', 'linkedin')), 0)::bigint as personal "
            "from person_identifiers group by 1")}

    def names_of(conn, ids: set) -> dict[int, dict]:
        return {r["id"]: {"id": r["id"], "name": r["name"]} for r in conn.execute(
            "select id, name from people where id = any(%s)", (list(ids),))} if ids else {}

    @app.get("/api/people/mentions/status")
    def status():
        with pg() as conn:
            row = conn.execute("select scanned_at from mention_state").fetchone()
            total = conn.execute("select count(*) as n from mentions").fetchone()["n"]
        return {"scanned": row["scanned_at"] if row else None, "mentions": total, "running": state["running"],
                "error": state["error"], "last": state["last"]}

    @app.post("/api/people/mentions/scan")
    def scan_now():
        if not start_scan(wait=False) and not state["running"]:
            raise HTTPException(500, "could not start")
        return {"running": True}

    @app.get("/api/people/mentions/review")
    def review(limit: int = 60, single: bool = False, q: str = ""):
        limit = max(1, min(limit, 200))
        with pg() as conn:
            index, _ = dictionary(conn)
            rules = read_rules(conn)
            groups = grouped(conn, index, rules)
            queue = sorted((g for g in groups if g["status"] in ("proposed", "ambiguous")), key=lambda g: (-g["n"], g["key"]))
            confirmed = [g for g in groups if g["status"] in ("auto", "confirmed")]
            weight = weights(conn)
            # a single word is only worth asking about when someone you really talk to carries it, and it came up twice
            worth = lambda g: " " in g["key"] or (g["n"] >= 2 and any(weight.get(c, (0, 0, 0))[2] >= PERSONAL for c in g["candidates"]))
            wanted = norm(q)
            single = single or bool(wanted)  # a search looks at everything, bare words included
            held_back = 0 if single else sum(1 for g in queue if not worth(g))
            if not single:
                queue = [g for g in queue if worth(g)]
            if wanted:  # the words, the person it was said with, or a person it may mean
                known = names_of(conn, {c for g in queue for c in g["candidates"]} | {g["with"] for g in queue if g["with"]})
                label = lambda i: known.get(i, {}).get("name", "")
                queue = [g for g in queue if wanted in norm(" ".join([g["key"], label(g["with"]), *(label(c) for c in g["candidates"])]))]
            together: dict[tuple, int] = {}
            for g in confirmed:
                if g["with"] and len(g["persons"]) == 1:  # a shared name says nothing about who is meant
                    together[(g["with"], g["persons"][0])] = together.get((g["with"], g["persons"][0]), 0) + g["n"]
            shown = queue[:limit]
            owner_idents: dict[int, list] = {}
            for ident, p in owners(conn).items():
                owner_idents.setdefault(p, []).append(ident)
            items = []
            for g in shown:
                where = "true" if g["with"] is None else "with_ident = any(%(idents)s)"  # no known other side: any
                samples = conn.execute(
                    f"select src, rec, ts, direction, shown, snippet from mentions where key = %(key)s and {where} "
                    "order by ts desc limit %(n)s",
                    {"key": g["key"], "idents": owner_idents.get(g["with"], []), "n": SAMPLES}).fetchall()
                items.append({**g, "ranked": rank(g, index, weight, together), "samples": samples})
            people_by_id = names_of(conn, {c["id"] for i in items for c in i["ranked"]} | {i["with"] for i in items if i["with"]})
        return {"total": len(queue), "reviewed": len(confirmed), "single_words_held_back": held_back,
                "items": [{"key": i["key"], "shown": i["samples"][0]["shown"] if i["samples"] else i["key"],
                           "with": people_by_id.get(i["with"]), "n": i["n"], "sent": i["out"], "received": i["in"],
                           "last": i["last"], "status": i["status"],
                           "candidates": [{**c, "name": people_by_id[c["id"]]["name"]} for c in i["ranked"] if c["id"] in people_by_id],
                           "samples": i["samples"]} for i in items]}

    @app.post("/api/people/mentions/unlink")
    async def unlink(request: Request):
        """Takes one link away: the words that counted `person` in conversations with `with` stop counting for them.
        A shared name keeps its other people; otherwise the words become 'not listed' in that conversation.
        Both are ordinary decisions, listed under Your decisions, and can be undone there."""
        data = await body(request)
        if not isinstance(data.get("with"), int) or not isinstance(data.get("person"), int):
            raise HTTPException(400, "with and person are required")
        other, person = data["with"], data["person"]

        def work() -> int:
            with pg() as conn:
                index, _ = dictionary(conn)
                found = [g for g in grouped(conn, index, read_rules(conn))
                         if g["with"] == other and person in g["persons"] and g["status"] in ("auto", "confirmed")]
                for g in found:
                    rest = without(g["persons"], person)
                    conn.execute("delete from mention_rules where key = %s and with_person = %s", (g["key"], other))
                    with conn.cursor() as cur:
                        cur.executemany("insert into mention_rules (key, with_person, verdict, person_id) values (%s, %s, %s, %s)",
                                        [(g["key"], other, "person", p) for p in rest] or [(g["key"], other, "other", None)])
                return len(found)

        try:
            return {"removed": await run_in_threadpool(work)}
        except psycopg.errors.ForeignKeyViolation:
            raise HTTPException(409, "that person no longer exists; reload the page")

    @app.get("/api/people/mentions/graph")
    def connections():
        """Pairs linked by names in messages, shaped like the photo connections: a person named in someone's
        conversations links to that someone, and to you (their name came up in your messages)."""
        with pg() as conn:
            index, _ = dictionary(conn)
            groups = [g for g in grouped(conn, index, read_rules(conn)) if g["status"] in ("auto", "confirmed") and g["persons"]]
            row = conn.execute("select id from people where is_self").fetchone()
            me = row["id"] if row else None
            edges: dict[tuple, dict] = {}

            def add(a, b, g):
                if a is None or b is None or a == b:
                    return
                e = edges.setdefault((min(a, b), max(a, b)), {"n": 0, "sent": 0, "received": 0, "first": g["first"], "last": g["last"], "shared": False})
                e["n"] += g["n"]
                e["sent"] += g["out"]
                e["received"] += g["in"]
                e["first"], e["last"] = min(e["first"], g["first"]), max(e["last"], g["last"])
                e["shared"] = e["shared"] or len(g["persons"]) > 1

            for g in groups:
                for p in g["persons"]:
                    add(g["with"], p, g)
                    add(me, p, g)
            top = sorted(edges.items(), key=lambda kv: (-kv[1]["n"], kv[0]))[:MAP_PAIRS]
            ids = {i for (a, b), _ in top for i in (a, b)}
            who = {r["id"]: {"id": r["id"], "name": r["name"], "is_self": r["is_self"]} for r in conn.execute(
                "select id, name, is_self from people where id = any(%s)", (list(ids),))} if ids else {}
        pairs = [{"a": who[a], "b": who[b], "messages": e["n"], "sent": e["sent"], "received": e["received"], "shared": e["shared"],
                  "first": e["first"].date().isoformat(), "last": e["last"].date().isoformat()}
                 for (a, b), e in top if a in who and b in who]
        return {"available": True, "total": len(edges), "pairs": pairs}

    @app.get("/api/people/mentions/counted")
    def counted(limit: int = 150, q: str = ""):
        """What is used without asking (whole names one person has, by words) and the decisions made."""
        limit = max(1, min(limit, 500))
        with pg() as conn:
            index, _ = dictionary(conn)
            rules = read_rules(conn)
            groups = grouped(conn, index, rules)
            auto: dict[str, dict] = {}
            for g in groups:
                if g["status"] == "auto":
                    e = auto.setdefault(g["key"], {"key": g["key"], "person": g["persons"][0], "n": 0, "talks": 0, "last": g["last"]})
                    e["n"] += g["n"]
                    e["talks"] += 1
                    e["last"] = max(e["last"], g["last"])
            everyone = sorted(auto.values(), key=lambda e: (-e["n"], e["key"]))
            hits: dict[tuple, int] = {}
            for g in groups:
                hits[(g["key"], g["with"])] = hits.get((g["key"], g["with"]), 0) + g["n"]
                hits[(g["key"], "all")] = hits.get((g["key"], "all"), 0) + g["n"]
            rows = conn.execute(
                "select key, with_person, verdict, person_id, created_at from mention_rules order by created_at desc, id").fetchall()
            decided: dict[tuple, dict] = {}
            for r in rows:
                e = decided.setdefault((r["key"], r["with_person"]), {**r, "people": []})
                if r["person_id"] is not None:
                    e["people"].append(r["person_id"])
            decided = list(decided.values())
            ids = {e["person"] for e in everyone} | {p for r in decided for p in r["people"]} | \
                  {r["with_person"] for r in decided if r["with_person"]}
            names = names_of(conn, ids)
            wanted = norm(q)
            if wanted:  # the words, the person they were counted for, or whose conversation it was
                label = lambda i: names.get(i, {}).get("name", "")
                everyone = [e for e in everyone if wanted in norm(f"{e['key']} {label(e['person'])}")]
                decided = [r for r in decided if wanted in norm(" ".join([r["key"], label(r["with_person"]), *(label(p) for p in r["people"])]))]
            top, decided = everyone[:limit], decided[:limit]
            shown = {r["key"]: r["shown"] for r in conn.execute(
                "select distinct on (key) key, shown from mentions where key = any(%s)",
                ([e["key"] for e in top] + [r["key"] for r in decided],))}
        return {
            "auto": [{**e, "shown": shown.get(e["key"], e["key"]), "person": names.get(e["person"])} for e in top],
            "decided": [{"key": r["key"], "shown": shown.get(r["key"], r["key"]), "verdict": r["verdict"],
                         "persons": [names[p] for p in r["people"] if p in names], "with": names.get(r["with_person"]), "at": r["created_at"],
                         "n": hits.get((r["key"], r["with_person"] if r["with_person"] else "all"), 0)} for r in decided]}

    NEAR = 3        # messages shown each side of the one that names someone
    WIDER = 700     # characters of a mail shown each side of the name

    def window(text: str, word: str) -> str:
        at = text.lower().find(word.lower())
        a = max(0, at - WIDER) if at >= 0 else 0
        b = min(len(text), at + len(word) + WIDER) if at >= 0 else min(len(text), 2 * WIDER)
        return ("…" if a else "") + text[a:b].strip() + ("…" if b < len(text) else "")

    def proton_body(message_id: str) -> tuple | None:
        try:
            import duckdb

            con = duckdb.connect(gold_db, read_only=True)
            try:
                return con.execute(
                    "select e.subject, e.from_addr, e.to_addrs, e.direction, e.timestamp_utc, p.body_text from silver_emails e "
                    "join read_parquet(?, union_by_name=true) p using (message_id) where e.message_id = ? limit 1",
                    [MAIL_PARTS, message_id]).fetchone()
            finally:
                con.close()
        except Exception as exc:
            print(f"mentions: proton body not read: {type(exc).__name__}", flush=True)
            return None

    @app.get("/api/people/mentions/context")
    def context(src: str, rec: str, word: str = ""):
        """More of what was said around a name: the messages either side of it, or a wider slice of the mail."""
        word = word[:200]
        if src == "message":
            if not rec.isdigit():
                raise HTTPException(400, "bad record")
            with pg() as conn:
                here = conn.execute("select id, ts, channel, direction, address, contact, body from messages where id = %s",
                                    (int(rec),)).fetchone()
                if not here:
                    raise HTTPException(404, "that message is gone")
                keep = "channel = %(channel)s and address = %(address)s and id <> %(id)s"
                before = conn.execute(f"select id, ts, direction, contact, left(body, 600) as body from messages where {keep} "
                                      "and ts <= %(ts)s and body <> '' order by ts desc, id desc limit %(n)s",
                                      {**here, "n": NEAR}).fetchall()
                after = conn.execute(f"select id, ts, direction, contact, left(body, 600) as body from messages where {keep} "
                                     "and ts > %(ts)s and body <> '' order by ts, id limit %(n)s", {**here, "n": NEAR}).fetchall()
            row = lambda r, here_: {"ts": r["ts"], "direction": r["direction"], "who": r["contact"], "text": r["body"] or "", "here": here_}
            items = [row(r, False) for r in reversed(before)] + [row({**here, "body": (here["body"] or "")[:2000]}, True)] + [row(r, False) for r in after]
            return {"kind": "message", "channel": here["channel"], "items": items}
        if src == "email":
            with pg() as conn:
                mail = conn.execute("select subject, from_addr, to_addrs, direction, ts, body from emails where message_id = %s limit 1",
                                    (rec,)).fetchone()
            if mail:
                mail = (mail["subject"], mail["from_addr"], mail["to_addrs"], mail["direction"], mail["ts"], mail["body"])
            else:
                mail = proton_body(rec)
            if not mail:
                raise HTTPException(404, "that mail's text is not available here")
            subject, sender, to, direction, ts, text = mail
            return {"kind": "email", "subject": subject, "from": sender, "to": (to or [])[:5], "direction": direction, "ts": ts,
                    "text": window(clean_mail(text), word)}
        raise HTTPException(400, "unknown source")

    async def body(request: Request) -> dict:
        try:
            data = await request.json()
        except ValueError:
            raise HTTPException(400, "send JSON")
        if not isinstance(data, dict):
            raise HTTPException(400, "send a JSON object")
        return data

    def decide_rule(data: dict) -> None:
        key = norm(str(data.get("key") or ""))
        verdict = data.get("verdict")
        if not key or verdict not in ("person", "not_name", "other", "unsure"):
            raise HTTPException(400, "key and verdict are required")
        persons = data.get("persons")
        if persons is None and isinstance(data.get("person"), int):
            persons = [data["person"]]
        persons = list(dict.fromkeys(persons or []))
        if verdict == "person":
            if not persons or len(persons) > 8 or not all(isinstance(p, int) for p in persons):
                raise HTTPException(400, "give one to eight people when the verdict is person")
        elif persons:
            raise HTTPException(400, "people are given only when the verdict is person")
        with_person = None if data.get("everywhere") or verdict == "not_name" else data.get("with")
        if with_person is not None and not isinstance(with_person, int):
            raise HTTPException(400, "with must be a person id")
        with pg() as conn:
            try:
                conn.execute(
                    "delete from mention_rules where key = %s and coalesce(with_person, 0) = coalesce(%s, 0)", (key, with_person))
                with conn.cursor() as cur:
                    cur.executemany("insert into mention_rules (key, with_person, verdict, person_id) values (%s, %s, %s, %s)",
                                    [(key, with_person, verdict, p) for p in (persons or [None])])
            except psycopg.errors.ForeignKeyViolation:
                raise HTTPException(409, "that person no longer exists; reload the page")

    @app.post("/api/people/mentions/decide")
    async def decide(request: Request):
        data = await body(request)
        await run_in_threadpool(decide_rule, data)
        return {"ok": True}

    @app.post("/api/people/mentions/undo")
    async def forget(request: Request):
        data = await body(request)
        key = norm(str(data.get("key") or ""))
        with_person = data.get("with")
        with pg() as conn:
            conn.execute("delete from mention_rules where key = %s and coalesce(with_person, 0) = coalesce(%s, 0)",
                         (key, with_person if isinstance(with_person, int) else None))
        return {"ok": True}

    @app.get("/api/people/{person_id}/mentions")
    def of_person(person_id: int):
        """Who names this person (and in whose conversation), and whom this person's conversations name."""
        with pg() as conn:
            if not conn.execute("select 1 from people where id = %s", (person_id,)).fetchone():
                raise HTTPException(404, "no such person")
            index, _ = dictionary(conn)
            groups = [g for g in grouped(conn, index, read_rules(conn)) if g["status"] in ("auto", "confirmed")]
            named: dict[int, dict] = {}
            naming: dict[int, dict] = {}

            def add(into: dict, who: int | None, g: dict):
                if who is None:
                    return
                e = into.setdefault(who, {"id": who, "n": 0, "sent": 0, "received": 0, "last": g["last"], "shared": False})
                e["shared"] = e["shared"] or len(g["persons"]) > 1  # counted for every person the words may mean
                e["n"] += g["n"]
                e["sent"] += g["out"]
                e["received"] += g["in"]
                e["last"] = max(e["last"], g["last"])

            for g in groups:
                if person_id in g["persons"]:
                    add(named, g["with"], g)       # said to someone else about this person
                if g["with"] == person_id:
                    for p in g["persons"]:
                        add(naming, p, g)           # said with this person about someone else
            ids = {*named, *naming}
            by_id = names_of(conn, ids)
            for e in [*named.values(), *naming.values()]:
                e["name"] = by_id.get(e["id"], {}).get("name")
            quote = lambda rows: sorted((e for e in rows.values() if e["name"]), key=lambda e: (-e["n"], e["name"]))[:25]
            return {"named_by": quote(named), "names": quote(naming)}
