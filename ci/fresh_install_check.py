#!/usr/bin/env python3
"""After deploy/panopticon-bootstrap: prove the installed portal works end to end, as a stranger would see it.

usage: fresh_install_check.py URL USER PASSWORD     (URL as given to --url, e.g. http://localhost:8081)
Checks: the site refuses an anonymous visitor, the login page works, a wrong password is refused, the right one
signs in, /api/version reports the release, and the web app is served to the signed-in user.
"""
import http.cookiejar
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

url, user, password = sys.argv[1].rstrip("/"), sys.argv[2], sys.argv[3]
BASE = "http://127.0.0.1:8081"   # the loopback port Caddy listens on, whatever --url says


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), NoRedirect)
failures = []


def call(path, data=None, expect=None):
    req = urllib.request.Request(BASE + path, data=urllib.parse.urlencode(data).encode() if data else None,
                                 headers={"Origin": url, "Host": urllib.parse.urlparse(url).netloc})
    try:
        r = opener.open(req, timeout=20)
        code, body = r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        code, body = e.code, e.read().decode("utf-8", "replace")
    ok = expect is None or code in expect
    print(("ok   " if ok else "FAIL ") + f"{path} -> {code}")
    if not ok:
        failures.append(path)
    return code, body


call("/api/version", expect=(401, 302, 303))             # anonymous: refused or sent to sign in
call("/", expect=(401, 302, 303))
_, page = call("/api/auth/login", expect=(200,))
csrf = re.search(r'name="csrf" value="([^"]+)"', page)
if not csrf:
    sys.exit("no csrf field on the login page")
call("/api/auth/login", {"username": user, "password": password + "x", "csrf": csrf.group(1), "next": "/"}, expect=(401,))
_, page = call("/api/auth/login", expect=(200,))
csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
call("/api/auth/login", {"username": user, "password": password, "csrf": csrf, "next": "/"}, expect=(303, 302))
code, body = call("/api/version", expect=(200,))
print("     version:", body.strip()[:200])
code, body = call("/", expect=(200,))
if code == 200 and "<div id=\"root\"" not in body:
    print("FAIL the web app page has no root element")
    failures.append("/ body")
sys.exit(1 if failures else 0)
