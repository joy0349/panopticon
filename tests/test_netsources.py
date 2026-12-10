"""Tailscale, gateway and Authentik readers: pure parsing, no database and no network."""
import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "importers"))
import netsources as ns  # noqa: E402
import pull  # noqa: E402

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


class Tailscale(unittest.TestCase):
    def test_only_connected_devices(self):
        rows = ns.tailscale_online({"devices": [
            {"nodeId": "n1", "hostname": "phone", "user": "alice@example.test", "os": "android", "connectedToControl": True,
             "addresses": ["100.64.0.1"]},
            {"nodeId": "n2", "hostname": "old", "connectedToControl": False},
            {"hostname": "no-id", "connectedToControl": True}]}, NOW)
        self.assertEqual([(r["key"], r["label"], r["owner"], r["os"]) for r in rows], [("n1", "phone", "alice@example.test", "android")])
        self.assertNotIn("100.64.0.1", repr(rows))  # peer addresses are not kept

    def test_unexpected_answer(self):
        with self.assertRaises(pull.Refused):
            ns.tailscale_online([], NOW)


LEASES = (f"{int(NOW.timestamp()) + 3600} aa:bb:cc:00:00:01 192.168.50.50 pixel * \n"
          f"{int(NOW.timestamp()) - 60} aa:bb:cc:00:00:02 192.168.50.51 expired *\n"
          f"0 AA:BB:CC:00:00:03 192.168.50.52 * *\n"
          "garbage line\n")
CLIENTS = ('#---clients\n#iface hostapd.phy0-ap0\n{"freq": 5180, "clients": {"aa:bb:cc:00:00:01": {"auth": true}, '
           '"aa:bb:cc:00:00:09": {"auth": true}, "aa:bb:cc:00:00:0a": {"auth": false}}}\n#iface hostapd.bad\nnot json\n')


class Gateway(unittest.TestCase):
    def test_leases_and_wifi(self):
        got = {r["key"]: r for r in ns.parse_gateway(LEASES + CLIENTS, NOW)}
        self.assertEqual(set(got), {"aa:bb:cc:00:00:01", "aa:bb:cc:00:00:03", "aa:bb:cc:00:00:09"})
        self.assertEqual(got["aa:bb:cc:00:00:01"]["label"], "pixel")       # hostname from the lease
        self.assertEqual(got["aa:bb:cc:00:00:01"]["os"], "wifi")           # associated: Wi-Fi beats lease
        self.assertEqual(got["aa:bb:cc:00:00:03"]["label"], "aa:bb:cc:00:00:03")  # no hostname: the MAC
        self.assertEqual(got["aa:bb:cc:00:00:09"]["os"], "wifi")


class Authentik(unittest.TestCase):
    def test_rows_and_context_never_read(self):
        payload = {"results": [
            {"pk": "1", "action": "login", "created": "2026-12-08T11:00:00.123456789Z", "app": "authentik.events",
             "user": {"username": "alice", "email": "alice@example.test"}, "client_ip": "192.168.50.5", "context": {"password": "hunter2"}},
            {"pk": "2", "action": "login_failed", "created": "2026-12-08T11:01:00Z", "user": {"username": "anonymous"},
             "context": {"username": "typed-secret"}},
            {"pk": "3", "action": "model_created", "created": "2026-12-08T11:02:00Z"},
            {"pk": "4", "action": "login", "created": "garbage"}]}
        rows = ns.auth_rows(payload)
        self.assertEqual([(r["uid"], r["action"], r["ok"], r["app"]) for r in rows], [("1", "login", True, "events"), ("2", "login_failed", False, None)])
        self.assertNotIn("hunter2", repr(rows))
        self.assertNotIn("typed-secret", repr(rows))

    def test_unexpected_answer(self):
        with self.assertRaises(pull.Refused):
            ns.auth_rows({"detail": "nope"})

    def test_paging_stops_when_old_enough(self):
        calls = []

        def get(path, **params):
            calls.append(params["page"])
            page = [{"pk": f"{params['page']}-{i}", "action": "login", "created": "2026-12-08T10:00:00Z"} for i in range(100)]
            return {"results": page}

        rows = ns.fetch_auth(get, dt.datetime(2026, 12, 8, 11, 0, tzinfo=UTC))
        self.assertEqual(calls, [1])
        self.assertEqual(rows, [])  # all older than `since`


if __name__ == "__main__":
    unittest.main()
