"""Run: python -m unittest discover -s tests   (stdlib only; synthetic data)."""
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "importers"))
import parsers  # noqa: E402

SMS = """<?xml version='1.0' encoding='UTF-8'?>
<smses count="3">
  <sms address="(555) 010-0001" date="1764763200000" type="1" body="hi there" contact_name="Alex Example" />
  <sms address="+15550100001" date="1764763260000" type="2" body="yo" contact_name="(Unknown)" />
  <mms date="1764763300000" msg_box="1" address="+15550100002~+15550100001" m_id="abc" contact_name="Group">
    <parts>
      <part ct="text/plain" text="group text" />
      <part ct="image/jpeg" text="null" data="AAAA" />
    </parts>
  </mms>
</smses>
"""
CALLS = """<?xml version='1.0' encoding='UTF-8'?>
<calls count="2">
  <call number="5550100001" duration="65" date="1764763200000" type="2" contact_name="Alex Example" />
  <call number="" duration="0" date="1764763400000" type="3" />
</calls>
"""


def write(text, suffix):
    f = tempfile.NamedTemporaryFile("w", suffix=suffix, delete=False, encoding="utf-8")
    f.write(text)
    f.close()
    return f.name


class Sms(unittest.TestCase):
    def test_sms_and_mms(self):
        rows = list(parsers.sms_backup(write(SMS, ".xml")))
        self.assertEqual([k for k, _ in rows], ["message"] * 3)
        a, b, c = (r for _, r in rows)
        self.assertEqual((a["address"], a["direction"], a["contact"]), ("+15550100001", "in", "Alex Example"))
        self.assertEqual((b["direction"], b["contact"]), ("out", None))
        self.assertEqual((c["channel"], c["body"], c["address"]), ("mms", "group text", "+15550100001~+15550100002"))
        self.assertEqual(len({r["dedupe"] for _, r in rows}), 3)

    def test_calls(self):
        rows = [r for _, r in parsers.sms_backup(write(CALLS, ".xml"))]
        self.assertEqual((rows[0]["direction"], rows[0]["duration_s"]), ("out", 65))
        self.assertEqual((rows[1]["direction"], rows[1]["address"]), ("missed", "unknown"))

    def test_addresses(self):
        self.assertEqual(parsers.normalise_address("1 (555) 010-0001"), "+15550100001")
        self.assertEqual(parsers.normalise_address("+44 20 7946 0000"), "+442079460000")
        self.assertEqual(parsers.normalise_address("22395"), "22395")
        self.assertEqual(parsers.normalise_address("AMAZON"), "amazon")


class Timeline(unittest.TestCase):
    def test_on_device_export(self):
        doc = {"semanticSegments": [
            {"startTime": "2026-11-01T10:00:00.000-04:00", "endTime": "2026-11-01T11:00:00.000-04:00",
             "timelinePath": [{"point": "40.0001°, -75.0001°", "time": "2026-11-01T10:05:00.000-04:00"}]},
            {"startTime": "2026-11-01T11:00:00Z", "endTime": "2026-11-01T12:00:00Z",
             "visit": {"topCandidate": {"placeId": "x", "semanticType": "HOME",
                                        "placeLocation": {"latLng": "40.0°, -75.0°"}}}}],
            "rawSignals": [{"position": {"LatLng": "40.01°, -75.01°", "timestamp": "2026-11-01T12:00:00Z",
                                         "accuracyMeters": 12}}, {"wifiScan": {}}]}
        rows = list(parsers.google_timeline(doc))
        self.assertEqual([k for k, _ in rows], ["point", "visit", "point"])
        self.assertAlmostEqual(rows[0][1]["lon"], -75.0001)
        self.assertEqual(rows[1][1]["label"], "HOME")
        self.assertEqual(rows[2][1]["accuracy_m"], 12)

    def test_records_json(self):
        doc = {"locations": [{"latitudeE7": 400001000, "longitudeE7": -736918000,
                              "timestamp": "2020-01-01T00:00:00Z"}, {"timestamp": "2020-01-01T00:00:00Z"}]}
        rows = list(parsers.google_timeline(doc))
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(rows[0][1]["lat"], 40.0001)


class OwnTracks(unittest.TestCase):
    def test_location(self):
        row = parsers.owntracks({"_type": "location", "lat": 40.0, "lon": -75.0, "tst": 1764763200,
                                 "vel": 36, "batt": 80, "acc": 5})
        self.assertAlmostEqual(row["speed_mps"], 10.0)
        self.assertEqual(row["battery_pct"], 80)

    def test_rejects(self):
        self.assertIsNone(parsers.owntracks({"_type": "lwt", "tst": 1}))
        self.assertIsNone(parsers.owntracks({"_type": "location", "lat": 999, "lon": 0, "tst": 1}))
        self.assertIsNone(parsers.owntracks({"_type": "location", "lat": "1", "lon": 0, "tst": 1}))


class HealthBatch(unittest.TestCase):
    def test_valid(self):
        samples, deleted, daily = parsers.health_batch({
            "samples": [{"type": "heart_rate", "uid": "a", "start": "2026-12-01T10:00:00Z", "value": 61, "unit": "bpm"}],
            "deleted": [{"type": "sleep", "uid": "b"}],
            "daily": [{"date": "2026-12-01", "metric": "Step count", "value": 5}]})
        self.assertEqual((samples[0]["value"], samples[0]["end_ts"], samples[0]["data"]), (61.0, None, {}))
        self.assertEqual((len(deleted), daily[0]["value"]), (1, 5.0))

    def test_rejects(self):
        good = {"type": "heart_rate", "uid": "a", "start": "2026-12-01T10:00:00Z"}
        for bad in ([1], {"samples": [{**good, "type": "Bad Type"}]}, {"samples": [{**good, "uid": ""}]},
                    {"samples": [{**good, "value": "x"}]}, {"samples": [{**good, "value": float("nan")}]},
                    {"samples": [{**good, "data": {"k": "\x00"}}]}, {"samples": [good] * 5001},
                    {"samples": [{**good, "start": "yesterday"}]}):
            with self.assertRaises(ValueError, msg=str(bad)[:80]):
                parsers.health_batch(bad)


class SurrogateReferences(unittest.TestCase):
    def test_emoji_written_as_surrogate_pairs(self):
        import os, tempfile
        xml = b'<smses count="1"><sms address="5550100001" date="1796137200000" type="1" body="hi &#55357;&#56832; &#0;" /></smses>'
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "sms.xml")
            with open(path, "wb") as fh:
                fh.write(xml)
            rows = list(parsers.sms_backup(path))
        self.assertEqual(rows[0][1]["body"], "hi 😀 ")


class ArchiveLimits(unittest.TestCase):
    def make(self, data: bytes, name="a.csv"):
        import io
        import zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(name, data)
        return zipfile.ZipFile(io.BytesIO(buf.getvalue()))

    def test_normal_member_reads(self):
        self.assertEqual(parsers.read_member(self.make(b"a,b\n1,2\n"), "a.csv"), b"a,b\n1,2\n")

    def test_too_big_is_refused(self):
        with self.assertRaises(ValueError):
            parsers.read_member(self.make(b"x" * 5000), "a.csv", limit=1000)

    def test_zip_bomb_ratio_is_refused(self):
        with self.assertRaises(ValueError):
            parsers.read_member(self.make(b"\0" * (20 * 1024 * 1024)), "a.csv")


if __name__ == "__main__":
    unittest.main()
