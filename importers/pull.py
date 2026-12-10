"""Shared by the collectors that read the user's own account on one of the cluster's services.
Reading only: the client can do nothing but GET, and it follows no redirects, so a key is never
carried to another address. Keys arrive in the environment (deploy/panopticon-pull)."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

PG_DSN = os.environ.get("PG_DSN", "dbname=panopticon")


class Refused(Exception):
    """Safe to show: carries no record text and no key."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def secret(*names: str, env=os.environ) -> str | None:
    return next((env[n].strip() for n in names if env.get(n, "").strip()), None)


def client(service: str, base: str, authorization: str):
    opener = urllib.request.build_opener(_NoRedirect)

    def get(path: str, **params):
        url = base + path + ("?" + urllib.parse.urlencode(params) if params else "")
        request = urllib.request.Request(url, method="GET", headers={"Authorization": authorization, "User-Agent": "panopticon"})
        for attempt in range(4):
            try:
                with opener.open(request, timeout=60) as r:
                    return json.loads(r.read() or b"null")
            except urllib.error.HTTPError as exc:
                if exc.code in (429, 500, 502, 503) and attempt < 3:
                    time.sleep(10 * (attempt + 1))
                    continue
                if exc.code in (401, 403):
                    raise Refused(f"{service} refused the key ({exc.code})") from None
                raise Refused(f"{service} answered {exc.code} to {path.split('?')[0][:40]}") from None
            except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError):
                if attempt == 3:
                    raise Refused(f"{service} could not be read") from None
                time.sleep(5 * (attempt + 1))

    return get


def note(conn, name: str, ok: bool, detail: str) -> None:
    conn.execute(
        "insert into sync_state (name, ran, ok, detail, good) values (%(n)s, now(), %(ok)s, %(d)s, case when %(ok)s then now() end) "
        "on conflict (name) do update set ran = now(), ok = %(ok)s, detail = %(d)s, good = case when %(ok)s then now() else sync_state.good end",
        {"n": name, "ok": ok, "d": detail[:500]})
