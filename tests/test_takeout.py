"""Google Takeout parsers, with a synthetic archive (no real data)."""
import datetime as dt
import io
import json
import os
import sys
import tarfile
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "importers"))
import takeout  # noqa: E402

MY_ACTIVITY_HTML = (
    '<html><body><div class="mdl-grid"><div class="outer-cell"><div class="mdl-grid">'
    '<div class="header-cell mdl-cell"><p class="mdl-typography--title">YouTube<br></p></div>'
    '<div class="content-cell mdl-cell mdl-cell--6-col mdl-typography--body-1">Watched '
    '<a href="https://example.test/watch?v=1">Test vidéo</a><br>'
    '<a href="https://example.test/c">Test channel</a><br>Dec 1, 2026, 5:00:00 PM EST<br></div>'
    '<div class="content-cell mdl-cell mdl-cell--6-col mdl-typography--body-1 mdl-typography--text-right"></div>'
    '<div class="content-cell mdl-cell mdl-cell--12-col mdl-typography--caption"><b>Products:</b><br>YouTube</div>'
    "</div></div></div></body></html>"
)

MBOX = (
    b"From 1111@xxx Tue Dec 01 22:00:00 +0000 2026\r\n"
    b"X-Gmail-Labels: Inbox,Important\r\nMessage-ID: <a1@example.test>\r\n"
    b"Date: Tue, 1 Dec 2026 17:00:00 -0500\r\nFrom: =?utf-8?q?T=C3=A9st?= <sender@example.test>\r\n"
    b"To: me@example.test\r\nSubject: first\r\n\r\nhello\r\n>From the start\r\n\r\n"
    b"From 2222@xxx Tue Dec 01 23:00:00 +0000 2026\r\n"
    b"X-Gmail-Labels: Sent\r\nMessage-ID: <a2@example.test>\r\nDate: Tue, 1 Dec 2026 18:00:00 -0500\r\n"
    b"From: me@example.test\r\nTo: sender@example.test\r\nSubject: second\r\n"
    b"Content-Type: text/html; charset=utf-8\r\n\r\n<p>html <b>body</b></p>\r\n"
)

ICS = (
    "BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:e1\r\nDTSTART;TZID=America/New_York:20261201T100000\r\n"
    "DTEND:20261201T160000Z\r\nSUMMARY:Test\\, meeting with a long ti\r\n tle\r\n"
    "BEGIN:VALARM\r\nSUMMARY:alarm\r\nEND:VALARM\r\nEND:VEVENT\r\n"
    "BEGIN:VEVENT\r\nUID:e2\r\nDTSTART;VALUE=DATE:20261202\r\nSUMMARY:All day\r\nRRULE:FREQ=YEARLY\r\n"
    "END:VEVENT\r\nEND:VCALENDAR\r\n"
)

VCF = ("BEGIN:VCARD\nVERSION:3.0\nFN:Test Person\nitem1.EMAIL;TYPE=INTERNET:T@Example.test\n"
       "TEL;TYPE=CELL:(555) 010-0001\nEND:VCARD\n")

FILES = {
    "Takeout/Chrome/History.json": json.dumps({"Browser History": [
        {"title": "Example", "url": "https://example.test/", "time_usec": 1796137200000000, "page_transition": "LINK"}]}),
    "Takeout/My Activity/YouTube/MyActivity.html": MY_ACTIVITY_HTML,
    # the same watch, as the JSON export writes it: must produce the same dedupe key
    "Takeout/YouTube and YouTube Music/history/watch-history.json": json.dumps([
        {"header": "YouTube", "title": "Watched Test vidéo", "titleUrl": "https://example.test/watch?v=1",
         "time": "2026-12-01T22:00:00.123Z"}]),
    "Takeout/Location History/Records.json": json.dumps({"locations": [
        {"latitudeE7": 400001000, "longitudeE7": -736918000, "timestamp": "2026-12-01T15:00:00Z", "accuracy": 10}]}),
    "Takeout/Location History/Semantic Location History/2026/2026_DECEMBER.json": json.dumps({"timelineObjects": [
        {"placeVisit": {"location": {"latitudeE7": 427300000, "longitudeE7": -736800000, "name": "Test place"},
                        "duration": {"startTimestamp": "2026-12-01T16:00:00Z", "endTimestamp": "2026-12-01T17:00:00Z"}}}]}),
    "Takeout/Calendar/test.ics": ICS,
    "Takeout/Contacts/All Contacts/All Contacts.vcf": VCF,
    "Takeout/Mail/All mail Including Spam and Trash.mbox": MBOX,
    "Takeout/Fit/Daily activity metrics/Daily activity metrics.csv": "Date,Step count,Distance (m)\n2026-12-01,1234,\n",
    "Takeout/Keep/note.json": json.dumps({"title": "note", "textContent": "text", "createdTimestampUsec": 1796137200000000}),
    "Takeout/Google Photos/2026/IMG_0001.jpg": b"\xff\xd8\xff",
    "Takeout/Drive/a.txt": "x",
}


def build(path):
    if path.endswith(".zip"):
        with zipfile.ZipFile(path, "w") as zf:
            for name, data in FILES.items():
                zf.writestr(name, data)
    else:
        with tarfile.open(path, "w:gz") as tf:
            for name, data in FILES.items():
                raw = data.encode() if isinstance(data, str) else data
                info = tarfile.TarInfo(name)
                info.size = len(raw)
                tf.addfile(info, io.BytesIO(raw))


def read(path):
    rows, skipped = {}, []
    for name, opener in takeout.members(path):
        if opener is None:
            skipped.append(takeout.skip_group(name))
            continue
        with opener() as fh:
            for kind, row in takeout.handler_for(name)(fh, name):
                rows.setdefault(kind, []).append(row)
    return rows, sorted(skipped)


class MoreProducts(unittest.TestCase):
    def read(self, name, data):
        return list(takeout.handler_for(name)(io.BytesIO(data.encode()), name))

    def test_voice_texts(self):
        def message(who, tel, text):
            tag = f'<abbr class="fn" title="">{who}</abbr>' if who == "Me" else f'<span class="fn">{who}</span>'
            return (f'<div class="message"><abbr class="dt" title="2020-01-02T03:04:05.000-05:00">x</abbr>: '
                    f'<cite class="sender vcard"><a class="tel" href="tel:{tel}">{tag}</a></cite>: <q>{text}</q></div>')

        page = '<html><body><div class="hChatLog hfeed">' + message("Me", "+15550000001", "hi<br>there") \
            + message("Pat", "+15550000002", "yo") + "</div></body></html>"
        got = self.read("Takeout/Voice/Calls/+15550000002 - Text - 2020-01-02T08_04_05Z.html", page)
        self.assertEqual([(r["direction"], r["address"], r["contact"], r["body"]) for _, r in got],
                         [("out", "+15550000002", "Pat", "hi\nthere"), ("in", "+15550000002", "Pat", "yo")])

    def test_voice_call_and_voicemail(self):
        page = ('<div class="haudio"><span class="fn">t</span><div class="contributor vcard">x'
                '<a class="tel" href="tel:+15550000002"><span class="fn">Pat</span></a></div>'
                '<abbr class="published" title="2020-01-02T03:04:05.000-05:00">x</abbr><br />'
                '<abbr class="duration" title="PT1M23S">x</abbr><span class="description"><span class="full-text">call me'
                '</span></span></div>')
        got = self.read("Takeout/Voice/Calls/Pat - Voicemail - 2020-01-02T08_04_05Z.html", page)
        self.assertEqual([k for k, _ in got], ["call", "message"])
        self.assertEqual((got[0][1]["duration_s"], got[0][1]["contact"], got[1][1]["body"]), (83, "Pat", "call me"))
        self.assertIsNone(takeout.handler_for("Takeout/Voice/Spam/+1 - Text - x.html"))

    def test_chat_direction_comes_from_the_account(self):
        def message(who, i):
            return {"creator": {"name": who, "email": f"{who}@example.com"}, "text": "hello", "message_id": i,
                    "created_date": "Thursday, December 21, 2017 at 10:18:55\u202fPM UTC"}

        got = self.read("Takeout/Google Chat/Groups/DM x/messages.json",
                        json.dumps({"messages": [message("me", "1"), message("pat", "2")]}))
        mine, theirs = (takeout.chat_message(r, "me@example.com") for _, r in got)
        self.assertEqual((mine["direction"], mine["contact"], theirs["direction"], theirs["contact"]),
                         ("out", "pat", "in", "pat"))
        self.assertEqual(mine["ts"].hour, 22)

    def test_tasks_and_fit(self):
        got = self.read("Takeout/Tasks/Tasks.json", json.dumps(
            {"items": [{"title": "List", "items": [{"title": "Do", "status": "completed",
                                                    "completed": "2020-01-02T03:04:05Z"}]}]}))
        self.assertEqual((got[0][1]["product"], got[0][1]["detail"]), ("tasks", "List | completed"))
        tcx = ('<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2"><Activities>'
               '<Activity Sport="Walking"><Id>x</Id><Lap StartTime="2020-01-02T03:04:05.000Z"><TotalTimeSeconds>600'
               '</TotalTimeSeconds><DistanceMeters>800.4</DistanceMeters><Track><Trackpoint><Time>2020-01-02T03:05:00Z'
               '</Time><Position><LatitudeDegrees>40.0</LatitudeDegrees><LongitudeDegrees>-75.0</LongitudeDegrees>'
               '</Position><DistanceMeters>5</DistanceMeters></Trackpoint></Track></Lap></Activity></Activities>'
               '</TrainingCenterDatabase>')
        got = self.read("Takeout/Fit/Activities/a.tcx", tcx)
        self.assertEqual([k for k, _ in got], ["health", "point"])
        self.assertEqual((got[0][1]["value"], json.loads(got[0][1]["data"])["distance_m"]), (10.0, 800))
        sample = {"startTimeNanos": 1577934245000000000, "fitValue": [{"value": {"fpVal": v}} for v in (40.0, -75.0, 10, 5)]}
        got = self.read("Takeout/Fit/All Data/" + takeout.LOCATION_MEMBERS[0], json.dumps({"Data Points": [sample]}))
        self.assertEqual((got[0][0], got[0][1]["source"], got[0][1]["accuracy_m"]), ("point", "google-fit", 10))


class Archive(unittest.TestCase):
    def check(self, suffix):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "takeout-test" + suffix)
            build(path)
            rows, skipped = read(path)
        self.assertEqual(skipped, ["Drive", "Google Photos"])
        self.assertEqual({k: len(v) for k, v in rows.items()},
                         {"activity": 4, "point": 1, "visit": 1, "event": 2, "contact": 1, "email": 2, "metric": 1})
        watched = [a for a in rows["activity"] if a["product"] == "youtube"]
        self.assertEqual(len(watched), 2)
        self.assertEqual(watched[0]["dedupe"], watched[1]["dedupe"])
        self.assertEqual(watched[0]["ts"], dt.datetime(2026, 12, 1, 22, tzinfo=dt.timezone.utc))
        html = next(w for w in watched if w["detail"] == "Test channel")
        self.assertEqual(html["title"], "Watched Test vidéo")
        first, second = rows["email"]
        self.assertEqual((first["direction"], first["from_name"], first["labels"]),
                         ("received", "Tést", ["Inbox", "Important"]))
        self.assertIn("From the start", first["body"])
        self.assertEqual((second["direction"], second["body"]), ("sent", "html body"))
        timed, allday = rows["event"]
        self.assertEqual(timed["summary"], "Test, meeting with a long title")
        self.assertTrue(allday["all_day"])
        self.assertEqual(allday["rrule"], "FREQ=YEARLY")
        self.assertEqual(rows["contact"][0]["emails"], ["t@example.test"])
        self.assertEqual(rows["contact"][0]["phones"], ["+15550100001"])
        self.assertEqual(rows["metric"][0]["value"], 1234.0)
        self.assertEqual(rows["visit"][0]["label"], "Test place")

    def test_zip(self):
        self.check(".zip")

    def test_tgz(self):
        self.check(".tgz")


def mail(delivered=None, sent=None):
    n, extra = (sent, "X-Gmail-Labels: Sent\r\nFrom: ") if sent else (delivered, "Delivered-To: ")
    return (f"From 1@xxx Tue Dec 01 22:00:00 +0000 2026\r\n{extra}{n}\r\nSubject: s\r\n\r\nb\r\n").encode()


class Accounts(unittest.TestCase):
    def detect(self, files, suffix=".zip"):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "t" + suffix)
            saved = dict(FILES)
            FILES.clear()
            FILES.update(files)
            try:
                build(path)
            finally:
                FILES.clear()
                FILES.update(saved)
            return takeout.detect_account(path)

    def test_from_mail(self):
        box = mail(delivered="One@googlemail.com") * 6 + mail(delivered="alias@example.test")
        for suffix in (".zip", ".tgz"):
            self.assertEqual(self.detect({"Takeout/Mail/a.mbox": box}, suffix), "one@gmail.com")
        self.assertEqual(self.detect({"Takeout/Mail/a.mbox": mail(sent="two@example.test") * 5}), "two@example.test")

    def test_from_subscriber_file(self):
        self.assertEqual(self.detect({"Takeout/Google Account/Three@gmail.com.SubscriberInfo.html": "x"}),
                         "three@gmail.com")

    def test_never_guesses(self):
        split = mail(delivered="a@example.test") * 5 + mail(delivered="b@example.test") * 5
        for files in ({"Takeout/Mail/a.mbox": split}, {"Takeout/Mail/a.mbox": mail(delivered="a@example.test")},
                      {"Takeout/Drive/a.txt": "x"}):
            self.assertIsNone(self.detect(files))

    def test_export_id(self):
        a = takeout.export_id("takeout-20261201T000000Z-001.zip")
        self.assertEqual(a, takeout.export_id("takeout-20261201T000000Z-2-002.tgz"))
        self.assertNotEqual(a, takeout.export_id("takeout-20261201T000001Z-001.zip"))
        self.assertIsNone(takeout.export_id("my export.zip"))


class Dates(unittest.TestCase):
    def test_formats(self):
        utc = dt.timezone.utc
        for text, want in {
            "Dec 1, 2026, 12:00:05 AM UTC": dt.datetime(2026, 12, 1, 0, 0, 5, tzinfo=utc),
            "Sept 1, 2026, 12:30:00 PM GMT+02:00": dt.datetime(2026, 9, 1, 10, 30, tzinfo=utc),
        }.items():
            self.assertEqual(takeout.activity_date(text), want, text)
        self.assertIsNone(takeout.activity_date("1 déc. 2026, 17:00:00 EST"))


if __name__ == "__main__":
    unittest.main()
