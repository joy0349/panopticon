#!/usr/bin/env python3
"""Network sources, read only: Tailscale devices, Authentik sign-in events, the OpenWrt gateway's Wi-Fi clients.
`netsources.py tailscale|authentik|gateway` (run by deploy/panopticon-pull, keys from Infisical).

  tailscale  /api/v2/tailnet/-/devices every 5 min     -> net_presence (source tailscale): one interval per stretch
                                                          a device was connected to the control server
  gateway    DHCP leases + hostapd clients over ssh     -> net_presence (source gateway): who was on the LAN or Wi-Fi
  authentik  /api/v3/events/events/ every 15 min        -> auth_events: login, login_failed, logout, authorize_application

Never stored: the `context` of an Authentik event (a failed sign-in can carry what was typed), tokens, IP addresses
of tailnet peers. Pure functions first, so they are unit-testable without a database or a network."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile

import pull

UTC = dt.timezone.utc
GAP = dt.timedelta(minutes=12)   # polls are 5 min apart: a longer silence ends an interval
AUTHENTIK_URL = os.environ.get("AUTHENTIK_URL", "http://127.0.0.1:9000")
GATEWAY = os.environ.get("GATEWAY_HOST", "192.168.1.1")
AUTH_ACTIONS = ("login", "login_failed", "logout", "authorize_application")
MAC_RE = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")


def parse_time(value) -> dt.datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        got = dt.datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", value).replace("Z", "+00:00"))
    except ValueError:
        return None
    got = got if got.tzinfo else got.replace(tzinfo=UTC)
    return got if dt.datetime(2015, 1, 1, tzinfo=UTC) < got < dt.datetime.now(UTC) + dt.timedelta(days=1) else None


# ---------- Tailscale ----------
def tailscale_online(payload, now: dt.datetime) -> list[dict]:
    """Devices connected to the control server right now. Disconnected ones are not in the list: their
    interval simply stops growing."""
    if not isinstance(payload, dict) or not isinstance(payload.get("devices"), list):
        raise pull.Refused("Tailscale gave an unexpected answer")
    out = []
    for d in payload["devices"]:
        key = str(d.get("nodeId") or d.get("id") or "")
        if not key or not d.get("connectedToControl"):
            continue
        out.append({"key": key, "label": (d.get("hostname") or d.get("name") or key)[:120],
                    "owner": (d.get("user") or "")[:200] or None, "os": (d.get("os") or "")[:60] or None, "ts": now})
    return out


# ---------- gateway ----------
GATEWAY_CMD = ("cat /tmp/dhcp.leases; echo '#---clients'; for i in $(ubus list 'hostapd.*' 2>/dev/null); do "
               "echo \"#iface $i\"; ubus call $i get_clients 2>/dev/null; done")


def parse_gateway(text: str, now: dt.datetime) -> list[dict]:
    """DHCP leases (`expiry mac ip hostname clientid`) that are still valid, plus Wi-Fi clients that are
    associated (`ubus call hostapd.* get_clients`). A phone is listed once, with the hostname from its lease."""
    lease_part, _, client_part = text.partition("#---clients")
    names: dict[str, str] = {}
    out: dict[str, dict] = {}
    for line in lease_part.splitlines():
        f = line.split()
        if len(f) < 4 or not f[0].isdigit() or not MAC_RE.match(f[1].lower()):
            continue
        mac = f[1].lower()
        names[mac] = "" if f[3] == "*" else f[3][:120]
        if int(f[0]) == 0 or dt.datetime.fromtimestamp(int(f[0]), UTC) > now:
            out[mac] = {"key": mac, "label": names[mac] or mac, "owner": None, "os": "lan", "ts": now}
    for chunk in re.split(r"#iface ", client_part)[1:]:
        iface, _, body = chunk.partition("\n")
        try:
            clients = (json.loads(body or "{}").get("clients") or {})
        except ValueError:
            continue
        for mac, info in clients.items():
            mac = mac.lower()
            if MAC_RE.match(mac) and (info or {}).get("auth", True) is not False:
                out[mac] = {"key": mac, "label": names.get(mac) or mac, "owner": None, "os": "wifi", "ts": now}
    return list(out.values())


def extend_presence(conn, source: str, rows: list[dict]) -> int:
    """Grows each device's open interval to now, or starts a new one when the last ended over GAP ago."""
    n = 0
    with conn.transaction():
        for r in rows:
            got = conn.execute("update net_presence set end_ts = %(ts)s, label = %(label)s, "
                               "owner = coalesce(%(owner)s, owner), os = coalesce(%(os)s, os) "
                               "where id = (select id from net_presence where source = %(s)s and key = %(key)s "
                               "and end_ts >= %(ts)s - %(gap)s order by end_ts desc limit 1)",
                               {**r, "s": source, "gap": GAP})
            if got.rowcount == 0:
                conn.execute("insert into net_presence (source, key, label, owner, os, start_ts, end_ts) "
                             "values (%(s)s, %(key)s, %(label)s, %(owner)s, %(os)s, %(ts)s, %(ts)s) on conflict do nothing",
                             {**r, "s": source})
            n += 1
    return n


# ---------- Authentik ----------
def auth_rows(payload) -> list[dict]:
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise pull.Refused("Authentik gave an unexpected answer")
    out = []
    for e in payload["results"]:
        ts, action = parse_time(e.get("created")), e.get("action")
        if ts is None or action not in AUTH_ACTIONS or not e.get("pk"):
            continue
        user = e.get("user") or {}
        app = e.get("app") or ""
        out.append({"uid": str(e["pk"]), "ts": ts, "action": action,
                    "username": (user.get("username") or "")[:200] or None, "email": (user.get("email") or "")[:200] or None,
                    "app": app.removeprefix("authentik.")[:80] or None, "client_ip": (e.get("client_ip") or "")[:64] or None,
                    "ok": action != "login_failed"})  # `context` is deliberately not read
    return out


def store_auth(conn, rows: list[dict]) -> int:
    with conn.transaction():
        for r in rows:
            conn.execute("insert into auth_events (uid, ts, action, username, email, app, client_ip, ok) values "
                         "(%(uid)s, %(ts)s, %(action)s, %(username)s, %(email)s, %(app)s, %(client_ip)s, %(ok)s) "
                         "on conflict (uid) do nothing", r)
    return len(rows)


def fetch_auth(get, since: dt.datetime | None, max_pages: int = 20) -> list[dict]:
    out = []
    for page in range(1, max_pages + 1):
        got = get("/api/v3/events/events/", ordering="-created", page_size=100, page=page)
        rows = auth_rows(got)
        out += rows
        raw = got.get("results") or []
        oldest = parse_time(raw[-1].get("created")) if raw else None
        if len(raw) < 100 or (since and oldest and oldest < since):
            break
    return [r for r in out if not since or r["ts"] >= since]


# ---------- runners ----------
def run_tailscale(conn, key: str) -> str:
    get = pull.client("Tailscale", "https://api.tailscale.com", f"Bearer {key}")
    rows = tailscale_online(get("/api/v2/tailnet/-/devices", fields="default"), dt.datetime.now(UTC))
    return f"{extend_presence(conn, 'tailscale', rows)} devices connected"


def run_gateway(conn, key: str) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "id")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(key.strip().replace("\\n", "\n") + "\n")
        try:
            got = subprocess.run(
                ["ssh", "-i", path, "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "IdentitiesOnly=yes",
                 "-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={tmp}/known", f"panopticon-ro@{GATEWAY}", GATEWAY_CMD],
                capture_output=True, text=True, timeout=40)
        except (subprocess.TimeoutExpired, OSError):
            raise pull.Refused("the gateway could not be reached over ssh") from None
    if got.returncode != 0:
        raise pull.Refused("the gateway refused the key or the command")
    rows = parse_gateway(got.stdout, dt.datetime.now(UTC))
    return f"{extend_presence(conn, 'gateway', rows)} devices on the network"


def run_authentik(conn, token: str) -> str:
    get = pull.client("Authentik", AUTHENTIK_URL, f"Bearer {token}")
    got = conn.execute("select good from sync_state where name = 'authentik'").fetchone()
    since = got[0] - dt.timedelta(hours=1) if got and got[0] else None
    return f"{store_auth(conn, fetch_auth(get, since))} sign-in events read"


SOURCES = {"tailscale": (("TAILSCALE_API_KEY",), run_tailscale, "/tailscale", "TAILSCALE_API_KEY"),
           "authentik": (("AUTHENTIK_EVENTS_TOKEN",), run_authentik, "/authentik", "AUTHENTIK_EVENTS_TOKEN"),
           "gateway": (("GATEWAY_SSH_KEY",), run_gateway, "/gateway", "GATEWAY_SSH_KEY")}


def main(argv=None) -> int:
    import psycopg

    name = (argv or sys.argv)[1:2]
    if not name or name[0] not in SOURCES:
        print("usage: netsources.py tailscale|authentik|gateway", file=sys.stderr)
        return 2
    name = name[0]
    names, runner, folder, label = SOURCES[name]
    with psycopg.connect(pull.PG_DSN, autocommit=True) as conn:
        secret = pull.secret(*names)
        if not secret:
            pull.note(conn, name, False, f"waiting for {label} in Infisical (secrets store, folder {folder})")
            print("no key yet")
            return 0
        try:
            detail = runner(conn, secret)
        except pull.Refused as exc:
            pull.note(conn, name, False, str(exc))
            print(exc)
            return 1
        pull.note(conn, name, True, detail)
    print(json.dumps({"ok": detail}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
