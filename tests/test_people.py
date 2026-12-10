"""People linking, with made-up records."""
import datetime as dt
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "api"))
import people  # noqa: E402
from people import Group  # noqa: E402

T = [dt.datetime(2026, 1, d, tzinfo=dt.timezone.utc) for d in range(1, 10)]
PHONE, MAIL = ("phone", "+15550100001"), ("email", "pat@example.com")


class Linking(unittest.TestCase):
    def test_one_card_and_the_same_number_make_one_person(self):
        got = people.plan([Group([PHONE], "Patty", "sms"), Group([PHONE, MAIL], "Pat Example", "contact")], {}, {})
        self.assertEqual(len(got.new), 1)
        self.assertEqual(set(got.new[0].keys), {PHONE, MAIL})
        self.assertEqual(got.new[0].name, "Pat Example")

    def test_alike_names_stay_apart(self):
        got = people.plan([Group([PHONE], "Pat Example", "sms"),
                           Group([("ig_name", "Pat Example")], "Pat Example", "instagram")], {}, {})
        self.assertEqual(len(got.new), 2)

    def test_a_refresh_never_moves_an_identifier(self):
        got = people.plan([Group([PHONE, MAIL], "Pat", "contact")], {PHONE: 1, MAIL: 2}, {1: 100, 2: 100})
        self.assertEqual((got.new, got.attach, got.rename), ([], [], []))
        self.assertEqual(got.conflicts, {(1, 2)})

    def test_new_identifier_joins_and_manual_name_stays(self):
        got = people.plan([Group([PHONE, MAIL], "Pat", "contact")], {PHONE: 1}, {1: 100})
        self.assertEqual(got.attach, [(1, MAIL, None)])
        self.assertEqual(got.rename, [])

    def test_the_immich_name_comes_from_the_face_in_most_photos(self):
        def face(person, value, label, items):
            return {"person_id": person, "value": value, "label": label, "items": items}
        got = people.face_defaults([face(1, "a", "Pat", 2), face(1, "b", "Pat Example ", 40),
                                    face(2, "c", "?", 9), face(3, "d", None, 1), face(4, "e", "Sam", 0)])
        self.assertEqual(got, {1: "Pat Example", 4: "Sam"})

    def test_immich_names_outrank_every_source_but_a_typed_one(self):
        others = [rank for source, rank in people.RANK.items() if source not in ("manual", "immich")]
        self.assertTrue(people.RANK["manual"] > people.RANK["immich"] > max(others))

    def test_connections_count_each_person_once_a_picture(self):
        def face(asset, grp, day):
            return {"asset": asset, "grp": grp, "day": T[day].date()}
        rows = [face("p1", "a", 0), face("p1", "a2", 0), face("p1", "b", 0), face("p2", "a", 1), face("p2", "b", 1),
                face("p2", "c", 1), face("p3", "a", 1), face("p4", "a", 1), face("p4", "nobody", 1)]
        holder = {"a": 1, "a2": 1, "b": 2, "c": 3}
        got = people.co_appearances(rows, holder)
        self.assertEqual([(p["a"], p["b"], p["photos"]) for p in got], [(1, 2, 2), (1, 3, 1), (2, 3, 1)])
        self.assertEqual((got[0]["first"], got[0]["last"]), (T[0].date(), T[1].date()))
        self.assertEqual([s["asset"] for s in got[0]["assets"]], ["p2", "p1"])
        mine = people.co_appearances(rows, holder, focus=3)
        self.assertEqual([(p["a"], p["b"], p["photos"]) for p in mine], [(3, 1, 1), (3, 2, 1)])

    def test_connections_say_which_person_is_the_owner(self):
        class Rows(list):
            def fetchall(self):
                return self

        class Fake:
            def __init__(self, rows):
                self.rows = rows

            def execute(self, *_):
                return Rows(self.rows)

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        named = Fake([{"grp": "a", "id": 1, "name": "Me", "is_self": True},
                      {"grp": "b", "id": 2, "name": "Pat", "is_self": False}])
        faces = Fake([{"asset": "p1", "grp": g, "day": T[0].date()} for g in "ab"])
        tile = {"asset": "p1", "width": 10, "height": 10, "box": [0, 0, 5, 5]}
        with mock.patch.object(people, "immich_connect", return_value=faces), \
                mock.patch.object(people, "face_tiles", return_value={"b": tile}):
            got = people.connections_of(named)
        pair = got["pairs"][0]
        self.assertEqual((pair["a"]["is_self"], pair["b"]["is_self"]), (True, False))
        self.assertEqual(got["faces"], {2: tile})  # a face for each person that has one

    def test_short_codes_and_words_are_not_people(self):
        self.assertIsNone(people.address_key("22000"))
        self.assertIsNone(people.address_key("mybank"))
        self.assertEqual(people.address_key("+15550100001"), PHONE)
        self.assertFalse(people.usable("Instagram User"))

    def test_discord_one_to_one_conversations_belong_to_the_other_person(self):
        self.assertEqual(people.address_key("dm:100000000000000001"), ("discord", "100000000000000001"))
        self.assertIsNone(people.address_key("dm:not-an-id"))
        self.assertIsNone(people.address_key("1003"))  # a server or group channel id is nobody's address
        row = {"channel": "discord", "address": "dm:200", "contact": "Pal", "direction": "out", "n": 4, "first": T[0], "last": T[2]}
        self.assertEqual(people.message_stats([row]), {("discord", "200"): [4, T[0], T[2]]})

    def test_linkedin_one_to_one_conversations_belong_to_the_other_profile(self):
        self.assertEqual(people.address_key("li:ann-lee-123"), ("linkedin", "ann-lee-123"))
        self.assertEqual(people.address_key("li:Ann-Lee-123"), ("linkedin", "ann-lee-123"))
        self.assertIsNone(people.address_key("li:"))
        self.assertIsNone(people.address_key("li:two words"))
        self.assertIsNone(people.address_key("li-conv:c2"))  # a group conversation is nobody's address
        rows = [{"channel": "linkedin", "address": "li:ann", "contact": "Ann Lee", "direction": "out", "n": 2, "first": T[0], "last": T[1]},
                {"channel": "linkedin", "address": "li:ann", "contact": "Ann Lee", "direction": "in", "n": 1, "first": T[1], "last": T[2]},
                {"channel": "linkedin", "address": "li-conv:c2", "contact": "Team", "direction": "in", "n": 5, "first": T[0], "last": T[2]}]
        self.assertEqual(people.message_stats(rows), {("linkedin", "ann"): [3, T[0], T[2]]})

    def test_messages_are_split_by_where_they_happened(self):
        row = {"messages": 9, "texts": 5, "ig_dms": 3, "discord_msgs": 1, "mails": 0, "photos": 0, "is_self": False}
        rows = [{**row, "id": 1, "name": "a"}, {**row, "id": 2, "name": "b", "texts": 0, "ig_dms": 8, "discord_msgs": 0}]
        for key, first in (("texts", 1), ("ig_dms", 2), ("discord_msgs", 1)):
            self.assertIn(key, people.ORDERS)
            self.assertEqual(people.arrange(rows, key)[0]["id"], first)
        self.assertTrue(people.LISTING.count("as texts") == people.LISTING.count("as ig_dms") == people.LISTING.count("as discord_msgs") == 1)

    def test_linkedin_is_a_source_and_can_be_required(self):
        row = {"kinds": ["linkedin", "email"], "messages": 3, "mails": 0, "photos": 0}
        self.assertEqual(people.sources(row), {"linkedin", "email"})
        self.assertIn("linkedin", people.HAS)
        self.assertTrue(people.wanted_row(row, 2, 0, {"linkedin"}))
        self.assertFalse(people.wanted_row({**row, "kinds": ["email"]}, 0, 0, {"linkedin"}))

    def test_conversations(self):
        def row(thread, contact, direction, n):
            return {"channel": "instagram", "address": thread, "contact": contact, "direction": direction,
                    "n": n, "first": T[0], "last": T[1]}
        got = people.message_stats([row("one", "Pat", "in", 2), row("one", "Pat", "out", 3),
                                    row("grp", "Pat", "in", 1), row("grp", "Sam", "in", 4),
                                    row("grp", "Trip", "out", 9)])
        self.assertEqual(got[("ig_name", "Pat")][0], 6)
        self.assertEqual(got[("ig_name", "Sam")][0], 4)
        self.assertNotIn(("ig_name", "Trip"), got)

    def test_mail_only_counts_people_written_to(self):
        rows = [("1", T[0], "sent", "me@example.com", None, ["pat@example.com"], [], "a"),
                ("2", T[1], "received", "pat@example.com", "Pat Example", ["me@example.com"], [], "b"),
                ("3", T[2], "received", "news@shop.example", "Shop", ["me@example.com"], [], "c")]
        groups, stats, mine = people.mail_groups(rows, set())
        self.assertEqual([g.keys for g in groups], [[MAIL]])
        self.assertEqual(stats[MAIL][0], 2)
        self.assertEqual(mine, {("email", "me@example.com")})

    def test_program_addresses_are_not_people(self):
        for address in ("unsubscribe-0261481e22be8f@s5.example.com", "list@unsubscribe.example.com",
                        "no-reply@example.com", "DoNotReply@example.com", "u+3f67cd88a9158767aa12bd@example.com",
                        "bounce+123@example.com", "mjqwg2zlorxs4zdmmu@rcs.google.com", "Shop@BOT.rcs.google.com"):
            self.assertTrue(people.automated(address), address)
        for address in ("pat@example.com", "pat.noel@example.com", "deadbeef@example.com", "reply.pat@example.com", "pat@rcs.example.com"):
            self.assertFalse(people.automated(address), address)

    def test_instagram_names(self):
        export = [{"label_values": [{"title": "Owner", "dict": [{"dict": [
            {"label": "Name", "value": "Pat \u00c3\u0089xample"}, {"label": "Username", "value": "Pat.E"}]}]}]}]
        found = {}
        people.stated_names(export, found)
        self.assertEqual(found, {"pat.e": "Pat \u00c9xample"})
        by_handle, by_name = {"pat.e": "Pat Example"}, {"Pat Example": "pat.e"}
        self.assertEqual(people.instagram_of("ig_user", "pat.e", "pat.e", by_handle, by_name),
                         {"handle": "pat.e", "display": "Pat Example", "inferred": False})
        self.assertEqual(people.instagram_of("ig_name", "Pat Example", None, by_handle, by_name),
                         {"handle": "pat.e", "display": "Pat Example", "inferred": True})
        self.assertEqual(people.instagram_of("ig_name", "Sam", None, by_handle, by_name),
                         {"handle": None, "display": "Sam", "inferred": False})
        self.assertEqual(people.suggest([{"id": 1, "names": ["a"], "handles": [], "weight": 0},
                                         {"id": 2, "names": ["b"], "handles": [], "weight": 0}], set(), set(),
                                        extra={(1, 2): (3.5, "x")})[0]["reason"], "x")

    def test_merged_instagram_entries_fill_each_other(self):
        got = people.instagram_person([("ig_user", "pat.e", "pat.e"), ("ig_name", "Pat", None)], {}, {})
        self.assertEqual([(e["handle"], e["display"]) for e in got], [("pat.e", "Pat")] * 2)
        self.assertEqual(len(people.instagram_lines(got)), 1)
        two = people.instagram_person([("ig_user", "a", "a"), ("ig_user", "b", "b"), ("ig_name", "Pat", None)], {}, {})
        self.assertIsNone(two[2]["handle"])
        self.assertEqual(len(people.instagram_lines(two)), 3)

    def test_directory_filters_and_order(self):
        def r(name, kinds, messages=0, mails=0, photos=0, day=None, me=False):
            return {"name": name, "kinds": kinds, "messages": messages, "mails": mails, "photos": photos,
                    "r30": photos, "r90": mails, "r365": messages,
                    "last_ts": T[day] if day is not None else None, "is_self": me}
        a = r("a", ["ig_name", "ig_user"], messages=9, day=1)
        b = r("b", ["phone", "email", "immich"], mails=2, photos=1, day=3)
        c = r("c", None)
        self.assertEqual(len(people.sources(a)), 1)
        self.assertTrue(people.wanted_row(b, 3, 3, {"face", "mails"}))
        self.assertFalse(people.wanted_row(b, 0, 4, set()))
        self.assertFalse(people.wanted_row(a, 0, 0, {"instagram", "mails"}))
        self.assertTrue(people.wanted_row(c, 0, 0, set()))
        names = lambda order: [x["name"] for x in people.arrange([c, a, b], order)]
        self.assertEqual(names("sources"), ["b", "a", "c"])
        self.assertEqual(names("points"), ["a", "b", "c"])
        self.assertEqual(names("recent"), ["b", "a", "c"])
        self.assertEqual(names("name"), ["a", "b", "c"])
        self.assertEqual(names("r30"), ["b", "a", "c"])
        self.assertEqual(names("r365"), ["a", "b", "c"])

    def test_recent_activity_keeps_whole_history_thread_ownership(self):
        now = dt.datetime(2026, 6, 1, tzinfo=dt.timezone.utc)
        old = now - dt.timedelta(days=500)

        def message(contact, direction, r30, r90, r365):
            return {"channel": "instagram", "address": "grp", "contact": contact, "direction": direction,
                    "first": old, "last": now, "r30": r30, "r90": r90, "r365": r365}

        class Conn:
            def execute(self, sql, params=None):
                rows = [message("Pat", "in", 2, 3, 4), message("Sam", "in", 0, 0, 0),
                        message("Trip", "out", 9, 9, 9)] if "from messages" in sql else []
                return type("R", (), {"fetchall": lambda _: rows})()

        got = people.recent_counts(Conn(), [], set(), now)
        self.assertEqual(got, {("ig_name", "Pat"): [2, 3, 4]})

    def test_likeness(self):
        def why(a, b):
            result = people.likeness(people.norm(a).split(), people.norm(b).split())
            return result and result[1]
        self.assertEqual(why("Pat Example", "Pat Q. Example"), "one name contains the other")
        self.assertEqual(why("Alex Example", "Alexandra Example"), "short form of the first name")
        self.assertEqual(why("Jonathan Examplar", "Jonathon Examplar"), "similar spelling")
        self.assertEqual(why("Pat", "Pat Example"), "same first name")
        self.assertEqual(why("patexample", "Pat Example"), "same name, spaced differently")
        self.assertIsNone(why("Pat Example", "Sam Other"))
        self.assertIsNone(why("Pat Example", "Sam Example"))

    def test_matches_for_one_person(self):
        def p(i, name):
            return {"id": i, "names": [name], "handles": [], "weight": i}
        everyone = [p(1, "Pat")] + [p(i, f"Pat Number{w}") for i, w in zip(range(2, 7), "abcde")]
        self.assertEqual(len(people.suggest_for(1, everyone, set(), set())), 5)
        self.assertEqual(len(people.suggest_for(1, everyone, {(1, 2)}, set())), 4)
        # too common a first name to fill the shared list with
        self.assertFalse([s for s in people.suggest(everyone, set(), set()) if s["reason"] == "same first name"])

    def test_postponed_annotations_stay_off(self):
        with open(people.__file__, encoding="utf-8") as fh:
            self.assertNotIn("\nfrom __future__ import annotations", fh.read())

    def test_suggestions(self):
        def p(i, name, handles=()):
            return {"id": i, "names": [name], "handles": list(handles), "weight": i}
        everyone = [p(1, "Pat Example"), p(2, "example, pat"), p(3, "patexample", ["pat.example_"]), p(4, "Sam"),
                    p(5, "Sam"), p(6, "Alex Other")]
        pairs = {(s["a"], s["b"]): s["reason"] for s in people.suggest(everyone, set(), set())}
        self.assertEqual(pairs[(1, 2)], "same full name")
        self.assertEqual(pairs[(4, 5)], "same one-word name")
        self.assertIn((1, 3), pairs)
        self.assertFalse(any(6 in k for k in pairs))
        self.assertNotIn((1, 2), {(s["a"], s["b"]) for s in people.suggest(everyone, {(1, 2)}, set())})


class Aliases(unittest.TestCase):
    def rows(self, *pairs):
        return [{"source": s, "name": n} for s, n in pairs]

    def test_other_names_are_listed_once_with_every_source_that_uses_them(self):
        got = people.aliases_of(self.rows(("Mail", "alexander kim"), ("Google contact", "Alexander Kim"), ("Texts", "Alex"),
                                          ("Instagram", "Alex K.")), "Alex Kim")
        self.assertEqual([(a["name"], a["sources"]) for a in got],
                         [("Alexander Kim", ["Google contact", "Mail"]), ("Alex", ["Texts"]), ("Alex K.", ["Instagram"])])

    def test_the_shown_name_in_any_spelling_is_not_an_alias(self):
        self.assertEqual(people.aliases_of(self.rows(("Texts", "ALEX  kim"), ("Mail", "Alex Kim")), "Alex Kim"), [])

    def test_placeholders_and_addresses_are_not_names(self):
        self.assertEqual(people.aliases_of(self.rows(("Instagram", "Instagram User"), ("Mail", "+15550100001")), "Pat"), [])

    def test_names_are_collected_from_each_source(self):
        class Conn:
            def execute(self, sql, args=None):
                if "from contacts" in sql:
                    return [{"source": "google", "name": "Alexander Kim", "emails": ["AK@example.com"], "phones": ["+15550100001"]}]
                if "from messages" in sql:
                    return [{"address": "+15550100001", "contact": "Alex"}, {"address": "+15550100001", "contact": "Instagram"}]
                if "from calls" in sql:
                    return []
                return [{"kind": "immich", "value": "g1", "label": "Alex Kim"}, {"kind": "ig_user", "value": "alexk", "label": "alexk"},
                        {"kind": "ig_name", "value": "Alex K.", "label": None}]

        mail = [("m1", T[0], "received", "ak@example.com", "A. Kim", [], [], "hi"), ("m2", T[1], "sent", "me@example.com", "Me", ["ak@example.com"], [], "yo")]
        got = people.collect_names(Conn(), mail)
        self.assertEqual(got, {("phone", "+15550100001", "Google contact", "Alexander Kim"), ("email", "ak@example.com", "Google contact", "Alexander Kim"),
                               ("phone", "+15550100001", "Texts", "Alex"), ("email", "ak@example.com", "Mail", "A. Kim"),
                               ("immich", "g1", "Immich", "Alex Kim"), ("ig_name", "Alex K.", "Instagram", "Alex K.")})


class Months(unittest.TestCase):
    def test_months_are_stacked_by_channel_and_include_mail(self):
        rows = [{"month": "2026-01", "channel": "texts", "n": 3}, {"month": "2026-01", "channel": "instagram", "n": 2},
                {"month": "2026-03", "channel": "discord", "n": 1}]
        mails = [dt.datetime(2026, 1, 5, 12, tzinfo=dt.timezone.utc), dt.datetime(2026, 2, 6, 12, tzinfo=dt.timezone.utc)]
        got = people.month_bars(rows, mails)
        self.assertEqual([(m["month"], m["n"]) for m in got], [("2026-01", 6), ("2026-02", 1), ("2026-03", 1)])
        self.assertEqual(got[0]["by"], {"texts": 3, "instagram": 2, "mail": 1})

    def test_mail_is_with_the_other_side(self):
        got = people.mail_others(("m", T[0], "sent", "me@example.com", "Me", ["Pat@Example.com"], ["x@example.com"], "s"))
        self.assertEqual(got, {"pat@example.com", "x@example.com"})


if __name__ == "__main__":
    unittest.main()
