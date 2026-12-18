import datetime as dt
import pathlib
import sys
import unittest

sys.path[:0] = [str(pathlib.Path(__file__).resolve().parents[1] / "importers")]

import drive_pull as d  # noqa: E402

NOW = dt.datetime(2026, 12, 6, 12, tzinfo=dt.timezone.utc)
OLD = "2026-12-06T09:00:00.000Z"


def file(i, path="Meta/instagram-a.zip", size=10, modtime=OLD):
    return {"ID": i, "Path": path, "Size": size, "ModTime": modtime}


class Taking(unittest.TestCase):
    def test_new_and_changed_files_once_settled(self):
        found = [file("1"), file("2", "Meta/instagram-b.zip"), file("3", "Meta/instagram-c.zip", modtime="2026-12-06T11:59:00Z")]
        self.assertEqual([f["ID"] for f in d.wanted(found, {"1": (10, OLD)}, NOW)], ["2"])
        self.assertEqual([f["ID"] for f in d.wanted(found[:1], {"1": (9, OLD)}, NOW)], ["1"])


class Removing(unittest.TestCase):
    def test_only_unchanged_and_imported(self):
        found = [file("1"), file("2", "b.zip"), file("3", "c.zip", size=11)]
        taken = [("1", 10, OLD, "a"), ("2", 10, OLD, "b"), ("3", 10, OLD, "c")]
        self.assertEqual([f["ID"] for f in d.removable(found, taken, {"a": True, "b": False, "c": True})], ["1"])

    def test_two_files_of_one_name_are_left_alone(self):
        found = [file("1"), file("2")]
        self.assertEqual(d.wanted(found, {}, NOW), [])
        self.assertEqual(d.removable(found, [("1", 10, OLD, "a")], {"a": True}), [])


class Folders(unittest.TestCase):
    def test_loose_files_group_by_export(self):
        base = "Apps/Meta/meta-2026-Dec-05-14-13-17/instagram-some_one-2026-12-05-Ab1/"
        found = [file("1", base + "your_instagram_activity/likes/liked_posts.json"),
                 file("2", base + "personal_information/personal_information/personal_information.json"),
                 file("3", "Meta/instagram-a.zip"), file("4", "notes/instagram-ideas/list.txt")]
        got = d.folders(found)
        self.assertEqual(list(got), [base[:-1]])
        files = got[base[:-1]]
        self.assertEqual(files[0]["Inner"], "your_instagram_activity/likes/liked_posts.json")
        self.assertNotEqual(d.signature(files), d.signature(files[:1]))
        self.assertEqual(d.fresh(files, {"1": (10, OLD), "2": (10, OLD)}), [])
        self.assertEqual([f["ID"] for f in d.fresh(files, {"2": (10, OLD)})], ["1", "2"])


class Accounts(unittest.TestCase):
    MAIN = "Apps/Meta/meta-2026-Dec-11-04-24-15/instagram-__jo_y___-2026-12-11-LbUw3T8s/messages/x.json"
    OTHER = "Apps/Meta/meta-2026-Dec-11-04-25-54/instagram-joyh.photography-2026-12-11-ebKIyjRH/a.json"

    def test_empty_list_takes_everything(self):
        self.assertTrue(d.allowed(self.MAIN, "") and d.allowed(self.OTHER, ""))

    def test_only_listed_accounts(self):
        self.assertTrue(d.allowed(self.MAIN, "__jo_y___"))
        self.assertFalse(d.allowed(self.OTHER, "__jo_y___"))
        self.assertTrue(d.allowed(self.OTHER, " Joyh.Photography , __jo_y___"))
        self.assertTrue(d.allowed("Meta/instagram-__jo_y___-2026-12-05-1fXJc5kR.zip", "__jo_y___"))
        self.assertFalse(d.allowed("notes/readme.txt", "__jo_y___"))


if __name__ == "__main__":
    unittest.main()
