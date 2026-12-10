#!/usr/bin/env python3
"""Spotify listening history, as `activity` rows (source and product `spotify`).

Two origins:
- the Web API's recently played list, polled by panopticon-spotify.service (run as `collector`;
  rows without a manifest_id). It holds only the last 50 plays, with no listening time;
- the account data export ("Extended streaming history", or the shorter basic one), imported from
  the inbox by run.py. It has listening time and podcasts. IP addresses in it are not stored.
Where both saw one play, whichever was stored first stays.
"""
from __future__ import annotations

import bisect
import datetime as dt
import json
import os
import pathlib
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile

import parsers
import takeout

UTC = dt.timezone.utc
AUTH = pathlib.Path(os.environ.get("SPOTIFY_AUTH_FILE", "/var/lib/panopticon-spotify/auth.json"))
TOKEN_URL = "https://accounts.spotify.com/api/token"
RECENT_URL = "https://api.spotify.com/v1/me/player/recently-played?limit=50"
LIFETIME = dt.timedelta(days=182)  # Spotify ends a sign-in six months after it was given
MEMBER = re.compile(r"(?:^|/)(?:Streaming_?History[^/]*|endsong[^/]*)\.json$", re.I)
SHORTEST_MS = 30_000  # what Spotify itself counts as a play
NEAR = dt.timedelta(minutes=12)  # the two origins stamp a play at different moments of it


def link(uri) -> str | None:
    parts = str(uri or "").split(":")
    return f"https://open.spotify.com/{parts[1]}/{parts[2]}" if len(parts) == 3 and parts[0] == "spotify" else None


def play(ts: dt.datetime, what, who, album=None, url=None, played_ms=None, origin="export") -> tuple[str, dict]:
    length = f"{played_ms // 60000}m {played_ms // 1000 % 60:02d}s" if played_ms is not None else None
    title = takeout.clean(f"Listened to {what}", 2000)
    return "activity", {
        "ts": ts, "source": "spotify", "product": "spotify", "title": title, "url": url,
        "detail": takeout.clean(" | ".join(x for x in (who, album, length) if x), 2000),
        "dedupe": parsers.dedupe_key("spotify", origin, int(ts.timestamp()), url or f"{title}|{who}")}


class Seen:
    """Plays already stored by the other origin: (url, time) pairs."""

    def __init__(self, rows=()):
        self.times: dict = {}
        for url, ts in rows:
            self.times.setdefault(url, []).append(ts)
        for found in self.times.values():
            found.sort()

    def near(self, url, ts: dt.datetime) -> bool:
        found = self.times.get(url) or []
        i = bisect.bisect_left(found, ts - NEAR)
        return bool(url) and i < len(found) and found[i] <= ts + NEAR


def history(stream, seen: Seen):
    """One file of either export format."""
    short = already = 0
    for e in takeout.items(stream, "item"):
        if not isinstance(e, dict):
            continue
        if "ts" in e:  # extended
            ts, ms = parsers.parse_time(e["ts"]), int(e.get("ms_played") or 0)
            what = e.get("master_metadata_track_name") or e.get("episode_name") or e.get("audiobook_title")
            who = e.get("master_metadata_album_artist_name") or e.get("episode_show_name")
            album = e.get("master_metadata_album_album_name")
            url = link(e.get("spotify_track_uri") or e.get("spotify_episode_uri"))
        elif "endTime" in e:  # basic: UTC, to the minute
            ts = dt.datetime.strptime(e["endTime"], "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
            ms = int(e.get("msPlayed") or 0)
            what, who, album, url = e.get("trackName") or e.get("episodeName"), e.get("artistName") or e.get("podcastName"), None, None
        else:
            continue
        if not what or not takeout.plausible(ts):
            continue
        if ms < SHORTEST_MS:
            short += 1
        elif seen.near(url, ts):
            already += 1
        else:
            yield play(ts, what, who, album, url, ms)
    for what, count in (("plays under 30 seconds", short), ("plays already read from Spotify directly", already)):
        if count:
            yield "skipped", {"what": what, "count": count}


def export(path, name, seen: Seen):
    """Units of an export zip, for run.py."""
    with zipfile.ZipFile(path) as zf:
        members = [m for m in zf.namelist() if MEMBER.search(m)]
        if not members:
            raise ValueError("no streaming history files in this export")
        for member in members:
            def parse(member=member):
                with zf.open(member) as fh:
                    yield from history(fh, seen)
            yield member, parse


def recent(doc: dict, seen: Seen):
    for item in doc.get("items") or []:
        track = item.get("track") or {}
        if not track.get("name") or not item.get("played_at"):
            continue
        ts = parsers.parse_time(item["played_at"])
        url = (track.get("external_urls") or {}).get("spotify") or link(track.get("uri"))
        if not seen.near(url, ts):
            who = ", ".join(a.get("name", "") for a in track.get("artists") or [])
            yield play(ts, track["name"], who, (track.get("album") or {}).get("name"), url, origin="api")[1]


# ---------- the poller ----------
def keep(auth: dict, path: pathlib.Path = AUTH) -> None:
    new = path.with_suffix(".new")
    with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as fh:
        json.dump(auth, fh)
    os.replace(new, path)


def fetch(request) -> dict:
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def access_token(auth: dict) -> str:
    form = urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": auth["refresh_token"],
                                   "client_id": auth["client_id"]}).encode()
    got = fetch(urllib.request.Request(TOKEN_URL, data=form))
    if got.get("refresh_token"):  # it changes; losing the new one would end the sign-in
        auth["refresh_token"] = got["refresh_token"]
        keep(auth)
    return got["access_token"]


def main() -> int:
    if not AUTH.exists():
        print("Spotify is not connected yet")
        return 0
    import psycopg

    auth = json.loads(AUTH.read_text())
    try:
        token = access_token(auth)
        doc = fetch(urllib.request.Request(RECENT_URL, headers={"Authorization": f"Bearer {token}"}))
    except urllib.error.HTTPError as exc:
        reason = exc.read(300).decode("utf-8", "replace")
        if "invalid_grant" in reason:
            print("the Spotify sign-in has ended: run panopticon-spotify-connect.ps1 again", file=sys.stderr)
        else:
            print(f"Spotify answered {exc.code}: {reason}", file=sys.stderr)
        return 1
    with psycopg.connect(os.environ.get("PG_DSN", "dbname=panopticon")) as conn:
        exported = conn.execute("select url, ts from activity where source='spotify' and manifest_id is not null "
                                "and ts > now() - interval '60 days'").fetchall()
        rows = list(recent(doc, Seen(exported)))
        new = 0
        if rows:
            with conn.cursor() as cur:
                cur.executemany(
                    "insert into activity (ts, source, account, product, title, url, detail, dedupe) values "
                    "(%(ts)s, %(source)s, '', %(product)s, %(title)s, %(url)s, %(detail)s, %(dedupe)s) on conflict do nothing", rows)
                new = max(cur.rowcount, 0)
    left = (dt.datetime.fromisoformat(auth["authorized_at"]) + LIFETIME - dt.datetime.now(UTC)).days
    print(f"recent plays: {len(doc.get('items') or [])} listed, {new} new; sign-in good for about {max(left, 0)} more days"
          + (" - run the connect script again soon" if left < 14 else ""))
    if new == 50 and auth.get("polled"):
        print("all 50 listed plays were new: some may have been missed since the last run")
    if not auth.get("polled"):
        auth["polled"] = True
        keep(auth)
    return 0


if __name__ == "__main__":
    sys.exit(main())
