#!/usr/bin/env python3
"""The weather where the day was spent, from Open-Meteo (no key, no account).

This is the one place Panopticon sends anything derived from the location track to an outside
service, so it sends as little as will do: a position rounded to one decimal (about 10 km) and a
date range. Only that host, no redirects, no cookies, no identifiers."""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zoneinfo

TZ = os.environ.get("DEFAULT_TZ", "UTC")
ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
RECENT = "https://api.open-meteo.com/v1/forecast"  # the archive runs some days behind
LAG = 6
DAILY = "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,sunshine_duration"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def coarse(lat: float, lon: float) -> tuple[float, float]:
    return round(lat, 1), round(lon, 1)


def cells(rows: list[tuple]) -> dict:
    """{date: rounded position with the most points that day}. `rows`: (date, lat, lon, count)."""
    best: dict = {}
    for d, lat, lon, n in rows:
        cell = coarse(lat, lon)
        day = best.setdefault(d, {})
        day[cell] = day.get(cell, 0) + n
    return {d: max(v, key=v.get) for d, v in best.items()}


def plan(wanted: dict, today: dt.date) -> list[tuple]:
    """(url, params, dates asked for): one request per position per year, plus the recent days."""
    groups: dict = {}
    for d, cell in wanted.items():
        if d >= today:
            continue
        recent = (today - d).days <= LAG
        groups.setdefault((cell, recent, None if recent else d.year), []).append(d)
    out = []
    for (cell, recent, _), days in sorted(groups.items(), key=lambda g: min(g[1])):
        params = {"latitude": f"{cell[0]:.1f}", "longitude": f"{cell[1]:.1f}", "daily": DAILY, "timezone": TZ,
                  "temperature_unit": "fahrenheit", "precipitation_unit": "inch",
                  "start_date": min(days).isoformat(), "end_date": max(days).isoformat()}
        out.append((RECENT if recent else ARCHIVE, params, set(days)))
    return out


def readings(answer: dict, days: set) -> list[dict]:
    daily = answer.get("daily") or {}
    out = []
    for n, text in enumerate(daily.get("time") or []):
        d = dt.date.fromisoformat(text)

        def at(key):
            values = daily.get(key) or []
            return values[n] if n < len(values) else None

        if d in days and at("temperature_2m_max") is not None:
            sun = at("sunshine_duration")
            out.append({"day": d, "code": at("weather_code"), "high": at("temperature_2m_max"),
                        "low": at("temperature_2m_min"), "rain": at("precipitation_sum"),
                        "sun": None if sun is None else round(sun / 3600, 2)})
    return out


def fetch(url: str, params: dict) -> dict:
    assert url in (ARCHIVE, RECENT)
    request = urllib.request.Request(url + "?" + urllib.parse.urlencode(params), headers={"User-Agent": "weather-sync"})
    with urllib.request.build_opener(_NoRedirect).open(request, timeout=60) as r:
        return json.load(r)


def main() -> int:
    import psycopg

    import pull

    today = dt.datetime.now(zoneinfo.ZoneInfo(TZ)).date()
    stored = failed = 0
    with psycopg.connect(os.environ.get("PG_DSN", "dbname=panopticon"), autocommit=True) as conn:
        rows = conn.execute(
            "select (ts at time zone %s)::date, round(ST_Y(geom::geometry)::numeric, 1)::float8, "
            "round(ST_X(geom::geometry)::numeric, 1)::float8, count(*) from location_points group by 1, 2, 3", (TZ,)).fetchall()
        here = cells(rows)
        have = {d: (la, lo, at) for d, la, lo, at in conn.execute("select day, lat, lon, fetched from weather_days")}
        wanted = {}
        for d, cell in here.items():
            old = have.get(d)
            # again if the day was spent somewhere else after all, or was read before it had settled
            if not old or (old[0], old[1]) != cell or (old[2].date() - d).days <= LAG < (today - d).days:
                wanted[d] = cell
        for url, params, days in plan(wanted, today)[:200]:
            try:
                got = readings(fetch(url, params), days)
            except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError) as exc:
                failed += 1
                print(f"weather request failed: {type(exc).__name__} {getattr(exc, 'code', '')}", file=sys.stderr)
                if failed >= 3:
                    break
                continue
            for r in got:
                conn.execute(
                    "insert into weather_days (day, lat, lon, code, high_f, low_f, rain_in, sun_h) values "
                    "(%(day)s, %(lat)s, %(lon)s, %(code)s, %(high)s, %(low)s, %(rain)s, %(sun)s) on conflict (day) do update "
                    "set lat = excluded.lat, lon = excluded.lon, code = excluded.code, high_f = excluded.high_f, "
                    "low_f = excluded.low_f, rain_in = excluded.rain_in, sun_h = excluded.sun_h, fetched = now()",
                    {**r, "lat": float(params["latitude"]), "lon": float(params["longitude"])})
                stored += 1
            time.sleep(1)
        pull.note(conn, "weather", not failed, json.dumps({"stored": stored, "failed": failed}))
    print(json.dumps({"stored": stored, "failed": failed}))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
