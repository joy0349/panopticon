"""Names in message bodies, and who they mean, with made-up people."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "api"))
import mentions  # noqa: E402
import people  # noqa: E402

NAMES = {1: {"Priya Nair"}, 2: {"Priya Rao"}, 3: {"Sam Lee", "Sammy"}, 4: {"Mark Twain"}, 5: {"Ana"}, 6: {"Nair, Dev"}}
INDEX = mentions.build_index(NAMES)


def keys(text):
    return [k for k, *_ in mentions.find(text, INDEX)]


class Dictionary(unittest.TestCase):
    def test_forms_of_a_name(self):
        self.assertEqual(mentions.name_forms("Priya Nair"), [("priya nair", "full"), ("priya", "first")])
        self.assertEqual(mentions.name_forms("Ana"), [("ana", "single")])
        self.assertEqual(mentions.name_forms("Nair, Dev"), [("dev nair", "full"), ("dev", "first")])
        self.assertEqual(mentions.name_forms("pat@example.com"), [])
        self.assertEqual(mentions.name_forms("Dr. Sue"), [("dr sue", "full")])  # a title is not a first name
        self.assertEqual(mentions.name_forms("José (work)"), [("jose", "single")])

    def test_organisations_and_abbreviations_are_not_names(self):
        self.assertEqual(mentions.name_forms("Rensselaer Polytechnic Institute"), [])
        self.assertEqual(mentions.name_forms("Financial Aid Office"), [])
        self.assertEqual(mentions.name_forms("RPI"), [])
        self.assertEqual(mentions.name_forms("Ana"), [("ana", "single")])  # a short name in ordinary case stays

    def test_two_people_share_a_first_name(self):
        self.assertEqual(set(INDEX["priya"]), {1, 2})
        self.assertEqual(set(INDEX["priya nair"]), {1})

    def test_the_strongest_form_counts(self):
        index = mentions.build_index({1: {"Sam", "Sam Lee"}})
        self.assertEqual(index["sam"], {1: "single"})


class Finding(unittest.TestCase):
    def test_full_names_and_first_names(self):
        self.assertEqual(keys("Dinner with Priya Nair and Sam Lee, then Ana"), ["priya nair", "sam lee", "ana"])

    def test_one_word_names_need_a_capital(self):
        self.assertEqual(keys("saw priya and ana"), [])
        self.assertEqual(keys("saw Priya"), ["priya"])
        self.assertEqual(keys("saw priya nair"), ["priya nair"])  # two words are specific enough

    def test_an_ordinary_word_needs_the_middle_of_a_sentence(self):
        self.assertEqual(keys("Mark my words."), [])
        self.assertEqual(keys("Mark Twain wrote it"), ["mark twain"])
        index = mentions.build_index({1: {"Mark"}})
        self.assertEqual([k for k, *_ in mentions.find("Mark the date. I told Mark.", index)], ["mark"])

    def test_no_overlap_and_the_longest_wins(self):
        got = mentions.find("Priya Nair", INDEX)
        self.assertEqual([(k, s) for k, s, *_ in got], [("priya nair", "Priya Nair")])

    def test_addresses_and_links_are_not_read(self):
        self.assertEqual(mentions.clean_text("mail priya.nair@example.com or https://x.test/PriyaNair"), "mail   or  ")
        self.assertEqual(keys(mentions.clean_text("priya.nair@example.com")), [])

    def test_accents_and_case(self):
        index = mentions.build_index({1: {"José Núñez"}})
        self.assertEqual([k for k, *_ in mentions.find("saw JOSE NUNEZ today", index)], ["jose nunez"])


class Shares(unittest.TestCase):
    def test_an_instagram_share_is_not_read(self):
        share = "Joel sent an attachment.\nhttps://www.instagram.com/reel/abc/?igsh=1\nPriya Nair does a thing #cats"
        self.assertTrue(mentions.SHARE.match(share))
        self.assertTrue(mentions.SHARE.match("x\nhttps://youtu.be/abc\ncaption"))

    def test_typed_text_with_a_link_in_it_is_read(self):
        self.assertFalse(mentions.SHARE.match("look at this https://x.test/a\nPriya Nair"))
        self.assertFalse(mentions.SHARE.match("Priya Nair says hi"))
        self.assertFalse(mentions.SHARE.match("hi\nPriya Nair\nhttps://x.test"))

    def test_changing_the_rules_rereads_everything(self):
        before = mentions.keys_hash(INDEX)
        old = mentions.RULES
        try:
            mentions.RULES = old + 1
            self.assertNotEqual(before, mentions.keys_hash(INDEX))
        finally:
            mentions.RULES = old


class Unlinking(unittest.TestCase):
    def test_a_shared_name_keeps_the_other_people(self):
        self.assertEqual(mentions.without([1, 2], 1), [2])

    def test_a_name_that_meant_only_one_person_is_left_with_nobody(self):
        self.assertEqual(mentions.without([1], 1), [])
        self.assertEqual(mentions.without([1], 9), [1])


class Mail(unittest.TestCase):
    def test_quotes_and_what_follows_a_reply_marker_are_dropped(self):
        body = "Thanks, Ana\n> Priya Nair said hi\nOn Mon, 1 Jan 2026, Sam <s@x.test> wrote:\nSam Lee wrote this\n"
        self.assertEqual(mentions.clean_mail(body).strip(), "Thanks, Ana")

    def test_forwarded_and_original_message_markers(self):
        self.assertEqual(mentions.clean_mail("hi\n-----Original Message-----\nPriya Nair").strip(), "hi")
        self.assertEqual(mentions.clean_mail("hi\nFrom: Sam Lee <s@x.test>\nSent: x").strip(), "hi")

    def test_only_mail_with_people_you_have_written_to_counts(self):
        mine = {"pat@example.com"}
        self.assertEqual(mentions.mail_hit("received", "Pat@Example.com", [], mine), (True, "email:pat@example.com"))
        self.assertEqual(mentions.mail_hit("received", "news@shop.test", [], mine), (False, None))
        self.assertEqual(mentions.mail_hit("sent", None, ["a@x.test", "b@x.test"], mine), (True, "email:a@x.test"))


class Judging(unittest.TestCase):
    def judge(self, key, with_person=None, rules=None):
        return mentions.judge(key, with_person, INDEX, rules or {})

    def test_a_full_name_one_person_has_is_counted(self):
        got = self.judge("priya nair")
        self.assertEqual((got["status"], got["persons"]), ("auto", [1]))

    def test_a_first_name_one_person_has_is_proposed(self):
        self.assertEqual(self.judge("dev")["status"], "proposed")

    def test_a_shared_first_name_is_ambiguous(self):
        got = self.judge("priya")
        self.assertEqual((got["status"], got["candidates"]), ("ambiguous", [1, 2]))

    def test_the_other_side_of_the_conversation_is_a_greeting(self):
        self.assertEqual(self.judge("priya nair", with_person=1)["status"], "addressed")
        self.assertEqual(self.judge("priya", with_person=2)["status"], "addressed")

    def test_a_rule_for_this_conversation_beats_a_rule_for_all(self):
        rules = {("priya", None): {"verdict": "person", "persons": [1]},
                 ("priya", 3): {"verdict": "person", "persons": [2]}}
        self.assertEqual(self.judge("priya", 3, rules)["persons"], [2])
        self.assertEqual(self.judge("priya", 5, rules)["persons"], [1])

    def test_one_decision_can_name_several_people(self):
        rules = {("priya", 3): {"verdict": "person", "persons": [1, 2]}}
        got = self.judge("priya", 3, rules)
        self.assertEqual((got["status"], got["persons"]), ("confirmed", [1, 2]))
        self.assertEqual(self.judge("priya", 5, rules)["status"], "ambiguous")  # another conversation still asks

    def test_not_a_name_is_final(self):
        rules = {("mark twain", None): {"verdict": "not_name", "persons": []}}
        self.assertEqual(self.judge("mark twain", 3, rules)["status"], "dismissed")

    def test_no_idea_leaves_the_words_out_until_undone(self):
        rules = {("priya", 3): {"verdict": "unsure", "persons": []}}
        self.assertEqual(self.judge("priya", 3, rules)["status"], "dismissed")
        self.assertEqual(self.judge("priya", 3, rules)["persons"], [])
        self.assertEqual(self.judge("priya", 4, rules)["status"], "ambiguous")  # another conversation still asks
        self.assertEqual(self.judge("priya", 3)["status"], "ambiguous")          # undone: asked again

    def test_words_nobody_has_any_more_are_dismissed(self):
        self.assertEqual(self.judge("zelda")["status"], "dismissed")

    def test_ranking_prefers_the_person_you_write_to_and_the_one_named_in_this_conversation(self):
        group = {"key": "priya", "with": 3, "candidates": [1, 2]}
        weight = {1: (10, 0), 2: (200, 40)}
        self.assertEqual(mentions.rank(group, INDEX, weight, {})[0]["id"], 2)
        self.assertEqual(mentions.rank(group, INDEX, weight, {(3, 1): 30})[0]["id"], 1)


class Aliases(unittest.TestCase):
    def test_typed_aliases_join_the_ones_sources_give(self):
        found = [{"name": "Sammy", "sources": ["Texts"]}]
        got = people.with_typed(found, [{"name": "sammy"}, {"name": "Sam L"}, {"name": "Sam Lee"}], "Sam Lee")
        self.assertEqual([(a["name"], a["sources"], a["typed"]) for a in got],
                         [("Sammy", ["You", "Texts"], True), ("Sam L", ["You"], True)])

    def test_untyped_aliases_stay_untyped(self):
        got = people.with_typed([{"name": "Sammy", "sources": ["Texts"]}], [], "Sam Lee")
        self.assertEqual([a["typed"] for a in got], [False])

    def test_an_alias_is_a_name(self):
        self.assertEqual(people.tidy_alias("  Sam \n  L "), "Sam L")


if __name__ == "__main__":
    unittest.main()
