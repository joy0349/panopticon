"""Local sign-in (AUTH_MODE=local): users and password hashes in the `local_users` table, a login page
served by the API, a login throttle. No third-party dependency: passwords are hashed with scrypt from the
standard library.

Manage users on the host (as root):  panopticon-user add|passwd|remove|list [name]
"""
from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import hmac
import html
import os
import secrets
import sys
import threading
import time

_N, _R, _P = 2 ** 15, 8, 1          # about 100 ms and 32 MiB per check
_MAXMEM = 96 * 1024 * 1024
MIN_PASSWORD = 12


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, maxmem=_MAXMEM, dklen=32)
    return "scrypt$%d$%d$%d$%s$%s" % (_N, _R, _P, base64.b64encode(salt).decode(), base64.b64encode(digest).decode())


def verify_password(password: str, stored: str | None) -> bool:
    """Constant work whether or not the user exists: a missing or malformed hash is checked against a dummy."""
    try:
        scheme, n, r, p, salt, digest = (stored or "").split("$")
        if scheme != "scrypt":
            raise ValueError
        n, r, p = int(n), int(r), int(p)
        if not (2 ** 12 <= n <= 2 ** 20 and 1 <= r <= 16 and 1 <= p <= 4):
            raise ValueError
        want = base64.b64decode(digest, validate=True)
        got = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt, validate=True), n=n, r=r, p=p,
                             maxmem=_MAXMEM, dklen=len(want))
        return hmac.compare_digest(got, want)
    except (ValueError, TypeError):
        hashlib.scrypt(password.encode(), salt=b"\0" * 16, n=_N, r=_R, p=_P, maxmem=_MAXMEM, dklen=32)
        return False


class Throttle:
    """Too many failures for a key (a user name, an address) lock it for a while. In memory: a restart clears it."""

    def __init__(self, limit: int, window: float = 300, lock: float = 300):
        self.limit, self.window, self.lock = limit, window, lock
        self._fails: dict[str, list[float]] = {}
        self._mutex = threading.Lock()

    def wait(self, key: str) -> float:
        """Seconds the key must still wait; 0 when it may try."""
        now = time.time()
        with self._mutex:
            fails = [t for t in self._fails.get(key, []) if now - t < self.window]
            self._fails[key] = fails
            if len(fails) >= self.limit:
                return max(0.0, fails[-1] + self.lock - now)
            return 0.0

    def failed(self, key: str) -> None:
        with self._mutex:
            self._fails.setdefault(key, []).append(time.time())
            if len(self._fails) > 10_000:  # a flood of made-up names must not grow without bound
                oldest = sorted(self._fails, key=lambda k: self._fails[k][-1] if self._fails[k] else 0)[:5_000]
                for k in oldest:
                    self._fails.pop(k, None)

    def ok(self, key: str) -> None:
        with self._mutex:
            self._fails.pop(key, None)


by_user = Throttle(limit=5)
by_address = Throttle(limit=20)


def login_page(next_url: str, csrf: str, error: str = "") -> str:
    msg = f'<p class="err" role="alert">{html.escape(error)}</p>' if error else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Sign in - Panopticon</title>
<style>
:root {{ color-scheme: light dark; --bg:#f6f7f9; --fg:#1c2127; --card:#fff; --line:#c5cbd3; --accent:#2d72d2; --err:#cd4246; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg:#111418; --fg:#e8eaed; --card:#1c2127; --line:#404854; --accent:#4c90f0; --err:#fa999c; }} }}
body {{ margin:0; min-height:100vh; display:grid; place-items:center; background:var(--bg); color:var(--fg); font:15px system-ui,sans-serif; }}
form {{ background:var(--card); border:1px solid var(--line); border-radius:6px; padding:28px; width:min(340px,90vw); }}
h1 {{ font-size:20px; margin:0 0 18px; }}
label {{ display:block; font-size:13px; margin:12px 0 4px; }}
input {{ width:100%; box-sizing:border-box; padding:8px 10px; font:inherit; color:inherit; background:transparent; border:1px solid var(--line); border-radius:4px; }}
input:focus {{ outline:2px solid var(--accent); outline-offset:-1px; }}
button {{ margin-top:18px; width:100%; padding:9px; font:inherit; color:#fff; background:var(--accent); border:0; border-radius:4px; cursor:pointer; }}
.err {{ color:var(--err); margin:0 0 4px; font-size:13px; }}
</style></head><body>
<form method="post" action="/api/auth/login">
<h1>Panopticon</h1>{msg}
<input type="hidden" name="csrf" value="{html.escape(csrf)}">
<input type="hidden" name="next" value="{html.escape(next_url)}">
<label for="u">User name</label><input id="u" name="username" autocomplete="username" autocapitalize="none" required autofocus>
<label for="p">Password</label><input id="p" name="password" type="password" autocomplete="current-password" required>
<button type="submit">Sign in</button>
</form></body></html>"""


# ---------- storage ----------
def get_user(dsn: str, username: str) -> dict | None:
    import psycopg
    with psycopg.connect(dsn, connect_timeout=10) as c:
        row = c.execute("select username, password_hash, disabled from local_users where lower(username) = lower(%s)",
                        (username,)).fetchone()
    return {"username": row[0], "hash": row[1], "disabled": row[2]} if row else None


def touch(dsn: str, username: str) -> None:
    import psycopg
    with psycopg.connect(dsn, connect_timeout=10) as c:
        c.execute("update local_users set last_login = now() where username = %s", (username,))


# ---------- command line ----------
def _password() -> str:
    first = getpass.getpass("Password (at least %d characters): " % MIN_PASSWORD)
    if len(first) < MIN_PASSWORD:
        sys.exit("too short")
    if getpass.getpass("Again: ") != first:
        sys.exit("the two entries differ")
    return first


def main(argv: list[str] | None = None) -> None:
    import psycopg
    ap = argparse.ArgumentParser(description="Manage Panopticon local users")
    ap.add_argument("action", choices=["add", "passwd", "remove", "disable", "enable", "list"])
    ap.add_argument("username", nargs="?")
    args = ap.parse_args(argv)
    if args.action != "list" and not args.username:
        ap.error("a user name is needed")
    with psycopg.connect(os.environ.get("PG_DSN", "dbname=panopticon")) as c:
        if args.action == "list":
            for name, made, last, off in c.execute("select username, created, last_login, disabled from local_users order by 1"):
                print(f"{name}\tcreated {made:%Y-%m-%d}\tlast sign-in {last:%Y-%m-%d %H:%M}" if last else f"{name}\tcreated {made:%Y-%m-%d}\tnever signed in", "(disabled)" if off else "")
        elif args.action == "add":
            c.execute("insert into local_users (username, password_hash) values (%s, %s)", (args.username, hash_password(_password())))
        elif args.action == "passwd":
            if not c.execute("update local_users set password_hash = %s where username = %s returning 1", (hash_password(_password()), args.username)).fetchone():
                sys.exit("no such user")
        elif args.action == "remove":
            if not c.execute("delete from local_users where username = %s returning 1", (args.username,)).fetchone():
                sys.exit("no such user")
        else:
            if not c.execute("update local_users set disabled = %s where username = %s returning 1", (args.action == "disable", args.username)).fetchone():
                sys.exit("no such user")


if __name__ == "__main__":
    main()


def client_address(request) -> str:
    """The caller's address for throttling and the activity log. uvicorn runs with --proxy-headers and trusts
    only the local reverse proxy, so `request.client.host` is already the real client; reading X-Forwarded-For
    here would let a caller choose its own address (and so dodge the per-address login throttle)."""
    return request.client.host if getattr(request, "client", None) else "?"
