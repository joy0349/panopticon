#!/usr/bin/env python3
"""Phase 4: unattended analysis. Hourly, as `collector` (+ group `analytics` for the gold tables).

Derives visits and places from the location track, builds one value per day and measure, and from
those writes the insights feed (stale sources, unusual days, associations, "on this day") and a
weekly summary. Everything is arithmetic on this machine: no model, nothing sent anywhere.
`--visits` (every five minutes, panopticon-visits.timer) rebuilds only the visits.
Derived rows are rebuilt every run; the operator's decisions (dismissals, place names) are not.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import statistics
import sys
import zipfile
import zoneinfo

import activitywatch
from dailystats import (ANALYTICS_ONLY, METRICS, MIN_SHARED, ODD_SCORE, bh_adjust, detrended, oddness, p_value,
                        pearson, ranks)
import meta
import money
import patterns
import trips

PG_DSN = os.environ.get("PG_DSN", "dbname=panopticon")
GOLD_DB = os.environ.get("GOLD_DB", "/srv/local/gold/panopticon.duckdb")
TZ = os.environ.get("DEFAULT_TZ", "UTC")

STAY_RADIUS = 150      # metres
STAY_MINUTES = 10
MAX_SILENCE = dt.timedelta(hours=12)  # longer without a point and the phone's whereabouts are unknown
PLACE_RADIUS = 200

# ---------- places ----------
def metres(a_lat: float, a_lon: float, b_lat: float, b_lon: float) -> float:
    p1, p2 = math.radians(a_lat), math.radians(b_lat)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b_lon - a_lon) / 2) ** 2
    return 12_742_000 * math.asin(min(1.0, math.sqrt(h)))


def stay_points(points: list[tuple]) -> list[dict]:
    """Visits in one recorder's track: [(ts, lat, lon, accuracy_m or None)], in time order."""
    points = [p for p in points if p[3] is None or p[3] <= 200]
    out: list[dict] = []
    inside: list[tuple] = []
    lat = lon = 0.0

    def close():
        if len(inside) > 1 and inside[-1][0] - inside[0][0] >= dt.timedelta(minutes=STAY_MINUTES):
            out.append({"start": inside[0][0], "end": inside[-1][0], "lat": lat, "lon": lon, "points": len(inside)})

    for i, p in enumerate(points):
        if inside and p[0] - inside[-1][0] <= MAX_SILENCE:
            if metres(lat, lon, p[1], p[2]) <= STAY_RADIUS:
                inside.append(p)
                lat += (p[1] - lat) / len(inside)
                lon += (p[2] - lon) / len(inside)
                continue
            after = points[i + 1] if i + 1 < len(points) else None
            if after and after[0] - inside[-1][0] <= dt.timedelta(minutes=5) and metres(lat, lon, after[1], after[2]) <= STAY_RADIUS:
                continue  # a single stray fix
        close()
        inside, lat, lon = [p], p[1], p[2]
    close()
    return out


def without_overlaps(tracks: list[list[dict]]) -> list[dict]:
    """Two recorders of the same hours must not make two visits: the denser track wins."""
    kept: list[dict] = []
    for track in sorted(tracks, key=lambda t: -sum(v["points"] for v in t)):
        earlier = list(kept)
        for v in track:
            covered = sum(max(0.0, (min(v["end"], k["end"]) - max(v["start"], k["start"])).total_seconds()) for k in earlier)
            if covered * 2 < (v["end"] - v["start"]).total_seconds():
                kept.append(v)
    return sorted(kept, key=lambda v: v["start"])


def places(visits: list[dict], zone: dt.tzinfo, names: list[tuple] = ()) -> list[dict]:
    """Groups visits into places (setting each visit's place_id and label) and guesses home and work.
    `names` are the operator's own: [(lat, lon, name)]."""
    found: list[dict] = []
    for v in sorted(visits, key=lambda v: v["start"] - v["end"]):  # longest first: it seeds the place
        place = next((p for p in found if metres(p["lat"], p["lon"], v["lat"], v["lon"]) <= PLACE_RADIUS), None)
        if place is None:
            place = {"id": f"{v['lat']:.4f},{v['lon']:.4f}", "lat": v["lat"], "lon": v["lon"], "visits": []}
            found.append(place)
        place["visits"].append(v)
    for p in found:
        nights, workdays = set(), {}
        for v in p["visits"]:
            a, b = v["start"].astimezone(zone), v["end"].astimezone(zone)
            day = a.date()
            while day <= b.date():
                three = dt.datetime.combine(day, dt.time(3), a.tzinfo)
                if a <= three <= b:
                    nights.add(day)
                if day.weekday() < 5:
                    lo = max(a, dt.datetime.combine(day, dt.time(9), a.tzinfo))
                    hi = min(b, dt.datetime.combine(day, dt.time(17), a.tzinfo))
                    if hi > lo:
                        workdays[day] = workdays.get(day, 0) + (hi - lo).total_seconds() / 3600
                day += dt.timedelta(days=1)
        p["nights"] = len(nights)
        p["workdays"] = sum(1 for hours in workdays.values() if hours >= 3)
    # three nights at least: a weekend away is two
    home = max((p for p in found if p["nights"] >= 3), key=lambda p: p["nights"], default=None)
    work = max((p for p in found if p is not home and p["workdays"] >= 3), key=lambda p: p["workdays"], default=None)
    for p in found:
        named = min(((metres(p["lat"], p["lon"], lat, lon), name) for lat, lon, name in names), default=(None, None))
        if named[0] is not None and named[0] <= PLACE_RADIUS:
            p["label"] = named[1]
        else:
            p["label"] = "Home (guess)" if p is home else "Work (guess)" if p is work else None
        for v in p["visits"]:
            v["place_id"], v["label"] = p["id"], p["label"]
    return found


# ---------- daily series ----------
def union_hours(intervals: list[tuple]) -> float:
    """Hours covered by possibly overlapping (start, end) pairs."""
    total, until = 0.0, None
    for a, b in sorted(intervals):
        if until is None or a > until:
            total += (b - a).total_seconds()
            until = b
        elif b > until:
            total += (b - until).total_seconds()
            until = b
    return total / 3600


def filled(metric: str, rows: dict, today: dt.date, through: dt.date | None = None) -> dict:
    """Whole days only; counted measures get zeros between their first and last record. With
    `through`, zeros run to that day instead: up to it a day without a record is known to be quiet."""
    days = {d: float(v) for d, v in rows.items() if d < today and v is not None and d.year >= 2000}
    if days and METRICS[metric][3]:
        d, end = min(days), max(days)
        if through:
            end = min(through, today - dt.timedelta(days=1))
        while d <= end:
            days.setdefault(d, 0.0)
            d += dt.timedelta(days=1)
    return days


def number(value: float, unit: str) -> str:
    text = f"{value:,.0f}" if abs(value) >= 100 else f"{value:,.1f}".removesuffix(".0")
    return f"${text}" if unit == "$" else f"{text} {unit}".strip()


def merged(spans, slack: dt.timedelta = dt.timedelta(0)) -> list[tuple]:
    """Overlapping (start, end) pairs joined, as are those no more than `slack` apart."""
    out: list = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1] + slack:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def watch_log_spans(paths) -> list[tuple]:
    """(first, last) entry of the reels watch log in each Instagram export zip. The imported rows
    cannot tell this: where exports overlap, a row belongs to whichever was imported first."""
    spans = []
    for path in paths:
        try:
            with zipfile.ZipFile(path) as zf:
                for name in zf.namelist():
                    if name.endswith("story_interactions/stories_viewed.json") and "threads" not in name.split("/"):
                        with zf.open(name) as stream:
                            times = [t for item in meta.records(stream, None) if (t := meta.when(item.get("timestamp")))]
                        if times:
                            spans.append((min(times), max(times)))
        except Exception as exc:  # its days stay empty; the message could quote a record
            print(f"an Instagram export could not be read ({type(exc).__name__})", file=sys.stderr)
    return spans


# A log begins at the first reel after the export before it, so consecutive exports never quite meet.
REELS_SEAM = dt.timedelta(hours=2)


def reels_per_day(rows, spans, zone: dt.tzinfo) -> dict:
    """{day: different reels shown} from [(day, shortcode)] and the watch log's (first, last) spans.

    Meta files the reels watch log as "stories viewed" (its links are all /reel/ ones); the few
    reels listed only under "videos watched" are counted with it. Only a day lying wholly inside
    what the exports cover gets a figure: one begins and ends partway through a day, and a stretch
    none covers, longer than REELS_SEAM, is unknown, not zero."""
    codes: dict = {}
    for day, code in rows:
        if code:
            codes.setdefault(day, set()).add(code)
    out = {}
    for first, last in merged(spans, REELS_SEAM):
        day = first.astimezone(zone).date()
        while day <= last.astimezone(zone).date():
            after = day + dt.timedelta(days=1)
            if first <= dt.datetime.combine(day, dt.time(), zone) and dt.datetime.combine(after, dt.time(), zone) <= last:
                out[day] = len(codes.get(day, ()))
            day = after
    return out


# ---------- insights ----------
def anomalies(series: dict, today: dt.date, window: int = 14) -> list[dict]:
    """The most unusual day of the last two weeks per measure, against the 90 days before it."""
    out = []
    for metric, days in series.items():
        label, unit, family, _, smallest = METRICS[metric]
        if family == "weather":
            continue  # an odd day of weather is not news about the person
        best = None
        for back in range(1, window + 1):
            day = today - dt.timedelta(days=back)
            if day not in days or (found := oddness(days, day, smallest)) is None:
                continue
            score, mid = found
            diff = days[day] - mid
            # of two unusual days the recent one is the news, unless the older is far stranger
            weight = score * (1 - back / (2 * window))
            if score >= ODD_SCORE and abs(diff) >= smallest and (best is None or weight > best[0]):
                best = (weight, score, day, days[day], mid)
        if best:
            _, score, day, value, mid = best
            word = "high" if value > mid else "low"
            out.append({"key": f"unusual:{metric}:{day}", "kind": "unusual", "day": day, "score": score,
                        "title": f"Unusually {word} {label} on {day:%a %b} {day.day}",
                        "body": f"{number(value, unit)}, where a typical day in the 90 before it was {number(mid, unit)}."})
    return sorted(out, key=lambda i: -i["score"])[:10]


def correlations(series: dict, today: dt.date, years: int = 3) -> list[dict]:
    since = today - dt.timedelta(days=365 * years)
    flat = {m: detrended({d: v for d, v in days.items() if d >= since}) for m, days in series.items()}
    tested = []
    names = sorted(flat)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if METRICS[a][2] == METRICS[b][2]:
                continue  # steps against distance says nothing
            both = sorted(flat[a].keys() & flat[b].keys())
            if len(both) < MIN_SHARED:
                continue
            r = pearson(ranks([flat[a][d] for d in both]), ranks([flat[b][d] for d in both]))
            tested.append((p_value(r, len(both)), r, a, b, len(both)))
    # Benjamini-Hochberg at 1%: with this many pairs some would look related by chance
    related = [t for t, q in zip(tested, bh_adjust([t[0] for t in tested])) if q <= 0.01]
    strong, said = [], set()
    for t in sorted((t for t in sorted(related) if abs(t[1]) >= 0.2), key=lambda t: -abs(t[1])):
        families = frozenset((METRICS[t[2]][2], METRICS[t[3]][2]))
        if families not in said:  # "sleep and steps" need not be repeated for distance and active time
            said.add(families)
            strong.append(t)
    strong = strong[:8]
    out = []
    for _, r, a, b, n in strong:
        way = "more" if r > 0 else "less"
        strength = "clearly" if abs(r) >= 0.5 else "somewhat" if abs(r) >= 0.35 else "slightly"
        out.append({"key": f"link:{a}:{b}:{'up' if r > 0 else 'down'}", "kind": "link", "day": None, "score": abs(r),
                    "title": f"{METRICS[a][0][0].upper() + METRICS[a][0][1:]} and {METRICS[b][0]} move {'together' if r > 0 else 'opposite ways'}",
                    "body": f"On days with more {METRICS[a][0]} than usual there tended to be {strength} {way} "
                            f"{METRICS[b][0]} (rank correlation {r:+.2f} over {n} days). An association, not a cause."})
    return out


def on_this_day(series: dict, today: dt.date) -> list[dict]:
    out = []
    for back in range(1, 16):
        try:
            day = today.replace(year=today.year - back)
        except ValueError:
            continue  # 29 February
        parts = [f"{number(series[m][day], '')} {METRICS[m][0]}" for m in ("photos", "texts_sent", "instagram_sent", "discord_sent", "youtube", "steps")
                 if series.get(m, {}).get(day)]
        if parts:
            out.append({"key": f"thisday:{day}", "kind": "thisday", "day": day, "score": -back,
                        "title": f"On this day {back} year{'s' if back > 1 else ''} ago", "body": ", ".join(parts) + "."})
    return out[:5]


def stale(latest: list[tuple], now: dt.datetime) -> list[dict]:
    """`latest`: [(name, newest record or None, days it may be silent)] for sources that feed themselves."""
    out = []
    for name, last, allowed in latest:
        if last is None:
            continue
        silent = (now - last).total_seconds() / 86400
        if silent > allowed:
            out.append({"key": f"stale:{name}:{last.date()}", "kind": "stale", "day": last.date(), "score": silent,
                        "title": f"No new {name} for {int(silent)} day{'s' if int(silent) != 1 else ''}",
                        "body": f"The newest record is from {last.date():%b} {last.day}; normally it is at most {allowed} "
                                f"day{'s' if allowed != 1 else ''} old."})
    return sorted(out, key=lambda i: -i["score"])


def period_summary(series: dict, start: dt.date, end: dt.date, since: dt.date, enough: int, base: int) -> list[dict]:
    """The days from `start` to `end` beside those from `since` up to `start`."""
    items = []
    for metric, (label, unit, _, counted, _) in METRICS.items():
        days = series.get(metric, {})
        if not days or (counted and max(days) < end):
            continue  # a source that stops partway would read as a quiet period
        now = [v for d, v in days.items() if start <= d <= end]
        if len(now) < enough:
            continue
        before = [v for d, v in days.items() if since <= d < start]
        value = sum(now) if counted else statistics.fmean(now)
        usual = (statistics.fmean(before) * (len(now) if counted else 1)) if len(before) >= base else None
        if counted and not value and not usual:
            continue
        items.append({"metric": metric, "label": label, "unit": unit, "total": counted, "value": round(value, 2),
                      "usual": None if usual is None else round(usual, 2), "days": len(now)})
    return items


def week_summary(series: dict, today: dt.date) -> tuple[dt.date, list[dict]]:
    """The last whole week (Monday to Sunday) beside the average of the four before it."""
    monday = today - dt.timedelta(days=today.weekday() + 7)
    return monday, period_summary(series, monday, monday + dt.timedelta(days=6), monday - dt.timedelta(weeks=4), 4, 14)


def month_summary(series: dict, today: dt.date) -> tuple[dt.date, list[dict]]:
    """The last whole month beside the three before it."""
    end = today.replace(day=1) - dt.timedelta(days=1)
    start = end.replace(day=1)
    since = start
    for _ in range(3):
        since = (since - dt.timedelta(days=1)).replace(day=1)
    return start, period_summary(series, start, end, since, 20, 45)


def recent(series: dict, raw: dict, today: dt.date, length: int = 7) -> dict:
    """The last days one by one, today as far as it has got, and the whole days beside the four weeks
    before them. A day without a record stays empty: it is not known to be zero."""
    start = today - dt.timedelta(days=length)
    days = [start + dt.timedelta(days=n) for n in range(length + 1)]
    compared = {i["metric"]: i for i in period_summary(series, start, today - dt.timedelta(days=1), start - dt.timedelta(weeks=4), 1, 14)}
    rows = []
    for metric, (label, unit, family, counted, _) in METRICS.items():
        if family == "weather" or metric in ANALYTICS_ONLY:
            continue
        values = [series.get(metric, {}).get(d) for d in days[:-1]]
        now = raw.get(metric, {}).get(today)
        values.append(None if now is None else float(now))
        if not any(values):
            continue
        item = compared.get(metric, {})
        rows.append({"metric": metric, "label": label, "unit": unit, "total": counted,
                     "values": [None if v is None else round(v, 2) for v in values],
                     "value": item.get("value"), "usual": item.get("usual")})
    return {"days": [d.isoformat() for d in days], "rows": rows}


# ---------- database ----------
def photo_points(conn) -> int:
    """Where a photo was taken fills the track when nothing else recorded within half an hour."""
    import duckdb

    gold = duckdb.connect(GOLD_DB, read_only=True)
    try:
        rows = gold.execute(
            "select timestamp_utc, longitude, latitude from silver_photos where latitude is not null and timestamp_utc is not null "
            "and (latitude <> 0 or longitude <> 0) and not coalesce(has_suspect_date, false) "
            "and coalesce(visibility,'timeline') <> 'hidden'").fetchall()
    finally:
        gold.close()
    added = 0
    with conn.transaction():
        for ts, lon, lat in rows:
            ts = ts.replace(tzinfo=dt.timezone.utc) if not ts.tzinfo else ts
            added += conn.execute(
                "insert into location_points (ts, geom, source, device) "
                "select %(t)s, ST_SetSRID(ST_MakePoint(%(x)s, %(y)s), 4326)::geography, 'immich-photo', '' "
                "where not exists (select 1 from location_points where source <> 'immich-photo' "
                "and ts between %(t)s::timestamptz - interval '30 minutes' and %(t)s::timestamptz + interval '30 minutes') "
                "on conflict do nothing", {"t": ts, "x": lon, "y": lat}).rowcount
    return added


def build_visits(conn, zone) -> int:
    tracks: dict = {}
    for ts, source, device, lat, lon, acc in conn.execute(
            "select ts, source, device, ST_Y(geom::geometry), ST_X(geom::geometry), accuracy_m from location_points "
            "order by source, device, ts"):
        tracks.setdefault((source, device), []).append((ts, lat, lon, acc))
    visits = without_overlaps([stay_points(t) for t in tracks.values()])
    names = conn.execute("select ST_Y(geom::geometry), ST_X(geom::geometry), name from place_names").fetchall()
    places(visits, zone, names)
    with conn.transaction():
        conn.execute("delete from visits where source = 'derived'")
        with conn.cursor() as cur:
            cur.executemany(
                "insert into visits (start_ts, end_ts, geom, place_id, label, source) values "
                "(%s, %s, ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography, %s, %s, 'derived') on conflict do nothing",
                [(v["start"], v["end"], v["lon"], v["lat"], v["place_id"], v["label"]) for v in visits])
    return len(visits)


def build_trips(conn, today: dt.date) -> int:
    days: dict = {}
    for d, lat, lon in conn.execute(
            "select (ts at time zone %s)::date, ST_Y(geom::geometry), ST_X(geom::geometry) from location_points "
            "where coalesce(accuracy_m, 0) < 5000", (TZ,)):
        days.setdefault(d, []).append((lat, lon))
    found = trips.find(days, today)
    photos = []
    try:
        import duckdb

        gold = duckdb.connect(GOLD_DB, read_only=True)
        try:
            photos = gold.execute(
                "select local_date, latitude, longitude, concat_ws(', ', city, coalesce(state, country)) from silver_photos "
                "where city is not null and latitude is not null and not coalesce(has_suspect_date, false) "
                "and coalesce(visibility,'timeline') <> 'hidden'").fetchall()
        finally:
            gold.close()
    except Exception as exc:  # the trips stand without their names
        print(f"photo place names unavailable ({type(exc).__name__})")
    with conn.transaction():
        conn.execute("delete from trips")
        with conn.cursor() as cur:
            cur.executemany(
                "insert into trips (start_day, end_day, seen, km, lat, lon, places, ongoing) values (%s, %s, %s, %s, %s, %s, %s, %s)",
                [(t["start"], t["end"], t["seen"], t["km"], t["lat"], t["lon"], trips.named(t, photos), t["open"]) for t in found])
    return len(found)


def sleep_scores(rows) -> dict:
    """{wake-up day: score of that day's longest sleep} from [(day, start, end, score or None)].
    Where the longest has none, a record of the same hours (another wearable) may supply it."""
    by_day: dict = {}
    for day, start, end, score in rows:
        by_day.setdefault(day, []).append((end - start, start, end, score))
    out = {}
    for day, got in by_day.items():
        got.sort(key=lambda r: r[0], reverse=True)
        _, first, last, _ = got[0]
        score = next((s for _, a, b, s in got if s is not None and a < last and b > first), None)
        if score is not None:
            out[day] = score
    return out


def sleep_stages(rows) -> dict:
    """{stage: {wake-up day: minutes}} from [(day, start, end, data)]. Where records of one day
    overlap (watch and ring), the longest wins, as on the Health page."""
    by_day: dict = {}
    for day, start, end, data in rows:
        by_day.setdefault(day, []).append((start, end, data))
    out: dict = {stage: {} for stage in ("deep", "rem", "light", "awake")}
    for day, got in by_day.items():
        kept: list = []
        minutes = dict.fromkeys(out, 0.0)
        for start, end, data in sorted(got, key=lambda r: r[1] - r[0], reverse=True):
            if any(start < b and end > a for a, b in kept):
                continue
            kept.append((start, end))
            for session in (data or {}).get("sessions") or []:
                for stage in session.get("stages") or []:
                    if len(stage) == 3 and stage[2] in minutes:
                        minutes[stage[2]] += max(0, stage[1] - stage[0]) / 60
        if any(minutes.values()):  # a record without stages says nothing about them
            for stage, value in minutes.items():
                out[stage][day] = value
    return out


HINGE_WINDOW = 90   # days a rate looks back
HINGE_ENOUGH = 10   # a rate needs at least this many in the denominator


def hinge_rates(series: dict) -> dict:
    """Two trailing-window percentages from the daily counts: likes among likes and passes, and new conversations per
    like. Only the days the window holds, and only once the denominator is big enough to mean something."""
    out: dict = {"hinge_like_rate": {}, "hinge_chat_rate": {}}
    days = sorted(set(series.get("hinge_likes", {})) | set(series.get("hinge_skips", {})))
    if not days:
        return out
    day, end = days[0], days[-1]
    while day <= end:
        window = [day - dt.timedelta(days=n) for n in range(HINGE_WINDOW)]
        total = {m: sum(series.get(m, {}).get(d, 0) for d in window) for m in ("hinge_likes", "hinge_skips", "hinge_chats")}
        if total["hinge_likes"] + total["hinge_skips"] >= HINGE_ENOUGH:
            out["hinge_like_rate"][day] = 100 * total["hinge_likes"] / (total["hinge_likes"] + total["hinge_skips"])
        if total["hinge_likes"] >= HINGE_ENOUGH:
            out["hinge_chat_rate"][day] = 100 * total["hinge_chats"] / total["hinge_likes"]
        day += dt.timedelta(days=1)
    return out


def database_series(conn) -> dict:
    day = "(ts at time zone %(tz)s)::date"
    args = {"tz": TZ}
    zone = zoneinfo.ZoneInfo(TZ)

    def query(sql):
        return dict(conn.execute(sql, args).fetchall())

    out = {}
    for metric, source_name, scale in (("steps", "Step count", 1), ("distance_km", "Distance (m)", 0.001),
                                       ("active_min", "Active time (min)", 1), ("energy_score", "Energy score", 1)):
        # several sources can describe one day: the fullest, never the sum
        out[metric] = {d: v * scale for d, v in conn.execute(
            "select date, max(value) from daily_metrics where metric = %s group by date", (source_name,)).fetchall()}
    for metric, kind, expr, need in (("resting_hr", "heart_rate", "percentile_cont(0.05) within group (order by value)", 20),
                                     ("blood_oxygen", "blood_oxygen", "avg(value)", 1),
                                     ("skin_temp", "skin_temperature", "avg(value)", 1)):
        out[metric] = dict(conn.execute(
            f"select (start_ts at time zone %s)::date, {expr} from health_samples where type = %s and value > 0 "
            "group by 1 having count(*) >= %s", (TZ, kind, need)).fetchall())
    sleep: dict = {}
    for d, a, b in conn.execute("select (end_ts at time zone %(tz)s)::date, start_ts, end_ts from health_samples "
                                "where type = 'sleep' and end_ts > start_ts", args):
        sleep.setdefault(d, []).append((a, b))
    out["sleep_h"] = {d: h for d, v in sleep.items() if 1 <= (h := union_hours(v)) <= 18}
    out["sleep_score"] = sleep_scores(conn.execute(
        "select (end_ts at time zone %(tz)s)::date, start_ts, end_ts, (data->>'score')::float8 from health_samples "
        "where type = 'sleep' and end_ts > start_ts", args))
    for stage, days in sleep_stages(conn.execute(
            "select (end_ts at time zone %(tz)s)::date, start_ts, end_ts, data from health_samples "
            "where type = 'sleep' and end_ts > start_ts", args)).items():
        out[f"sleep_{stage}_min"] = days
    for metric, source_name in (("floors", "Floors climbed"), ("active_kcal", "Active calories (kcal)")):
        out[metric] = dict(conn.execute("select date, max(value) from daily_metrics where metric = %s "
                                        "and source = 'samsung-health' group by date", (source_name,)).fetchall())
    for metric, kind, expr, need in (
            ("avg_hr", "heart_rate", "avg(value)", 20),
            ("max_hr", "heart_rate", "max(coalesce((data->>'max')::float8, value))", 20),
            ("blood_oxygen_low", "blood_oxygen", "min(coalesce((data->>'min')::float8, value))", 1),
            ("weight_kg", "body_composition", "avg(value)", 1),
            ("body_fat_pct", "body_composition", "avg((data->>'body_fat_pct')::float8)", 1)):
        out[metric] = dict(conn.execute(
            f"select (start_ts at time zone %s)::date, {expr} from health_samples where type = %s and value > 0 "
            "group by 1 having count(*) >= %s", (TZ, kind, need)).fetchall())
    for metric, where in (
            ("instagram_received", "channel = 'instagram' and direction = 'in'"),
            ("reels_dm_sent", "channel = 'instagram' and direction = 'out' and body like '%%instagram.com/reel/%%'"),
            ("reels_dm_received", "channel = 'instagram' and direction = 'in' and body like '%%instagram.com/reel/%%'")):
        out[metric] = query(f"select {day}, count(*) from messages where {where} group by 1")
    for metric, products in (
            ("ig_likes", ["instagram like"]), ("ig_story_likes", ["instagram story like"]),
            ("ig_saves", ["instagram saved"]), ("ig_posts", ["instagram own story", "instagram own post"]),
            ("ig_comments", ["instagram comment"]), ("maps_lookups", ["maps"]),
            ("gemini_prompts", ["gemini apps"]), ("spotify_plays", ["spotify"])):
        out[metric] = dict(conn.execute(
            f"select {day}, count(*) from activity where lower(product) = any(%(p)s) group by 1",
            {**args, "p": products}).fetchall())
    # no Discord voice or game time: voice durations (milliseconds, by their size) are read as seconds,
    # and heartbeats without a session id merge into spans of months
    for metric, relation in (("ig_follows", "following"), ("ig_followers", "follower")):
        # an account in several exports is one row; one no longer followed may be gone
        out[metric] = dict(conn.execute(
            "select (since at time zone %(tz)s)::date, count(distinct lower(username)) from connections "
            "where source = 'instagram' and relation = %(r)s and since is not null group by 1",
            {**args, "r": relation}).fetchall())
    out["calls_n"] = query(f"select {day}, count(*) from calls group by 1")
    out["temp_low"] = query("select day, low_f::float8 from weather_days where low_f is not null")
    out["exercise_min"] = query(
        "select (start_ts at time zone %(tz)s)::date, sum(extract(epoch from end_ts - start_ts))::float8 / 60 "
        "from health_samples where type = 'exercise' and end_ts > start_ts and end_ts - start_ts < interval '12 hours' group by 1")
    for metric, where in (("texts_sent", "channel in ('sms','mms') and direction = 'out'"),
                          ("texts_received", "channel in ('sms','mms') and direction = 'in'"),
                          ("instagram_sent", "channel = 'instagram' and direction = 'out'"),
                          ("discord_sent", "channel = 'discord' and direction = 'out'")):
        out[metric] = query(f"select {day}, count(*) from messages where {where} group by 1")
    for metric, kind in (("hinge_likes", "like"), ("hinge_skips", "skip"), ("hinge_blocks", "block"),
                         ("hinge_sent", "sent"), ("hinge_received", "received"), ("hinge_chats", "chat")):
        out[metric] = dict(conn.execute(f"select {day}, count(*) from hinge_events where kind = %(k)s group by 1",
                                        {**args, "k": kind}).fetchall())
    out.update(hinge_rates(out))
    for metric, kind in (("github_prs", "pr_opened"), ("github_prs_merged", "pr_merged"), ("github_issues", "issue_opened"),
                         ("github_reviews", "review"), ("github_comments", "comment"), ("github_stars", "star"),
                         ("github_repos", "repo_created")):
        out[metric] = dict(conn.execute(f"select {day}, count(*) from github_events where kind = %(k)s group by 1",
                                        {**args, "k": kind}).fetchall())
    out["github_commits"] = dict(conn.execute(f"select {day}, sum(count) from github_events where kind = 'commit' group by 1", args).fetchall())
    exports = [p for (p,) in conn.execute(
        "select stored_path from manifest where kind = 'meta-instagram' and status = 'imported' and stored_path is not null")]
    out["reels_scrolled"] = reels_per_day(conn.execute(
        f"select {day}, substring(url from '/reel/([A-Za-z0-9_-]+)') from activity "
        "where source = 'instagram' and product in ('instagram story view', 'instagram video view') "
        "and url like %(reel)s", {**args, "reel": "%/reel/%"}).fetchall(), watch_log_spans(exports), zone)
    out["tasks_done"] = query("select (completed_at at time zone %(tz)s)::date, count(*) from tasks "
                              "where status = 2 and gone_at is null and completed_at is not null group by 1")
    out["watch_h"] = query("select (played_at at time zone %(tz)s)::date, sum(watched_s)::float8 / 3600 from watched group by 1")
    out["ai_prompts"] = query("select (ts at time zone %(tz)s)::date, count(*) from ai_messages where role = 'user' and ts is not null group by 1")
    screen: dict = {}
    for *_, a, b in activitywatch.active(activitywatch.rows(conn, dt.datetime(2000, 1, 1, tzinfo=dt.timezone.utc),
                                                            dt.datetime.now(dt.timezone.utc))):
        screen.setdefault(a.astimezone(zone).date(), []).append((a, b))
    out["screen_h"] = {d: union_hours(v) for d, v in screen.items()}
    out["unlocks"] = query("select (start_ts at time zone %(tz)s)::date, count(*) from screen_events where kind = 'unlock' group by 1")
    out["notifications"] = query(f"select {day}, count(*) from phone_events where kind = 'notification' "
                                 "and copy_of is distinct from 'notification' group by 1")
    for metric, column in (("temp_high", "high_f"), ("rain_in", "rain_in"), ("sun_h", "sun_h")):
        out[metric] = query(f"select day, {column}::float8 from weather_days where {column} is not null")
    out["call_min"] = query(f"select {day}, sum(duration_s)::float8 / 60 from calls group by 1")
    for metric, product in (("web_visits", "chrome"), ("youtube", "youtube"), ("searches", "search")):
        out[metric] = dict(conn.execute(
            f"select {day}, count(*) from activity where lower(product) = %(p)s group by 1", {**args, "p": product}).fetchall())
    return out


def settled(items: list[dict], end: dt.date, through: dict) -> list[dict]:
    """Without the totals of a period that ends after a measure's records are complete."""
    return [i for i in items if not (through.get(i["metric"]) and end > through[i["metric"]])]


def gold_series(conn) -> tuple[dict, list, dt.date | None]:
    """Photos, money and mail; mail is the union of Proton (gold) and Gmail (here), once per message."""
    import duckdb

    gold = duckdb.connect(GOLD_DB, read_only=True)
    try:
        out = {
            "photos": dict(gold.execute("select local_date, count(*) from silver_photos where not coalesce(has_suspect_date, false) "
                                        "and coalesce(visibility,'timeline') <> 'hidden' group by 1").fetchall()),
            "spend": {},
            "purchases": {},
        }
        cur = gold.execute(money.LEDGER)
        names = [c[0] for c in cur.description]
        ledger = [dict(zip(names, r)) for r in cur.fetchall()]
        rules = {payee: (category, source) for payee, category, source in conn.execute("select payee, category, source from spend_rules")}
        for t in money.marked(ledger, rules):
            if t["spending"]:
                out["spend"][t["local_date"]] = out["spend"].get(t["local_date"], 0) - t["amount"]
                out["purchases"][t["local_date"]] = out["purchases"].get(t["local_date"], 0) + 1
        pulled = gold.execute("select max(last_snapshot_utc) from silver_accounts").fetchone()[0]
        bank_through = money.covered_through(pulled, zoneinfo.ZoneInfo(TZ))
        proton = gold.execute("select message_id, local_date, direction from silver_emails where not is_spam and not is_trash").fetchall()
        latest = [("mail", gold.execute("select max(timestamp_utc) from silver_emails").fetchone()[0], 2),
                  ("bank transactions", gold.execute("select max(timestamp_utc) from silver_transactions").fetchone()[0], 5)]
    finally:
        gold.close()
    mail = {m: (d, direction) for m, d, direction in proton}
    for m, d, direction in conn.execute(
            "select message_id, (ts at time zone %s)::date, direction from emails where not is_spam and not is_trash", (TZ,)):
        mail.setdefault(m, (d, direction))
    for metric, direction in (("mail_received", "received"), ("mail_sent", "sent")):
        out[metric] = {}
        for d, way in mail.values():
            if way == direction:
                out[metric][d] = out[metric].get(d, 0) + 1
    return out, [(n, last.replace(tzinfo=dt.timezone.utc) if last and not last.tzinfo else last, days) for n, last, days in latest], bank_through


def main() -> int:
    import psycopg

    zone = zoneinfo.ZoneInfo(TZ)
    now = dt.datetime.now(dt.timezone.utc)
    today = now.astimezone(zone).date()
    if "--visits" in sys.argv[1:]:  # the five-minute run: only the stays, so a new place shows up soon
        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            print(f"{build_visits(conn, zone)} visits")
        return 0
    problems = []
    with psycopg.connect(PG_DSN, autocommit=True) as conn:
        try:
            photo_points(conn)
        except Exception as exc:
            problems.append(f"photo locations unavailable ({type(exc).__name__})")
        visits = build_visits(conn, zone)
        try:
            build_trips(conn, today)
        except Exception as exc:
            problems.append(f"trips unavailable ({type(exc).__name__})")
        raw = database_series(conn)
        latest = [(name, conn.execute(sql).fetchone()[0], days) for name, sql, days in (
            ("location points", "select max(ts) from location_points where source = 'owntracks'", 1),
            ("texts", "select max(ts) from messages where channel in ('sms','mms')", 3),
            ("calls", "select max(ts) from calls", 7),
            ("TickTick readings", "select max(good) from sync_state where name = 'ticktick'", 1),
            ("Jellyfin readings", "select max(good) from sync_state where name = 'jellyfin'", 1),
            ("Open WebUI readings", "select max(good) from sync_state where name = 'openwebui'", 1),
            ("GitHub readings", "select max(good) from sync_state where name = 'github'", 1),
            ("Samsung Health data", "select max(start_ts) from health_samples where source = 'samsung-health'", 3))]
        through: dict = {}
        try:
            more, newest, bank_through = gold_series(conn)
            through = {"spend": bank_through, "purchases": bank_through}
            raw.update(more)
            latest += newest
        except Exception as exc:  # being rebuilt: yesterday's values for these stay
            problems.append(f"analytics tables unavailable ({type(exc).__name__})")
        with conn.transaction():
            for metric, rows in raw.items():
                conn.execute("delete from daily_series where metric = %s", (metric,))
                with conn.cursor() as cur:
                    cur.executemany("insert into daily_series (metric, day, value) values (%s, %s, %s)",
                                    [(metric, d, v) for d, v in filled(metric, rows, today, through.get(metric)).items()])
        series: dict = {}
        for metric, d, v in conn.execute("select metric, day, value from daily_series order by metric, day"):
            if metric in METRICS and metric not in ANALYTICS_ONLY:
                series.setdefault(metric, {})[d] = v
        found = stale(latest, now) + anomalies(series, today) + correlations(series, today) + on_this_day(series, today)
        monday, items = week_summary(series, today)
        month, monthly = month_summary(series, today)
        items = settled(items, monday + dt.timedelta(days=6), through)
        monthly = settled(monthly, today.replace(day=1) - dt.timedelta(days=1), through)
        shapes = None
        try:
            shapes = patterns.collect(conn, GOLD_DB, zone)
            if shapes["problem"]:
                problems.append(shapes["problem"])
        except Exception as exc:  # the message could quote a record: keep the type only
            problems.append(f"patterns unavailable ({type(exc).__name__})")
        with conn.transaction():
            conn.execute("delete from insights")
            with conn.cursor() as cur:
                cur.executemany("insert into insights (key, kind, day, score, title, body) values (%(key)s, %(kind)s, "
                                "%(day)s, %(score)s, %(title)s, %(body)s) on conflict do nothing", found)
            conn.execute("insert into digests (week, items) values (%s, %s) on conflict (week) do update "
                         "set items = excluded.items, built = now()", (monday, json.dumps(items)))
            if monthly:
                conn.execute("insert into months (month, items) values (%s, %s) on conflict (month) do update "
                             "set items = excluded.items, built = now()", (month, json.dumps(monthly)))
            detail = {"visits": visits, "measures": len(series), "insights": len(found), "problems": problems,
                      "recent": recent(series, raw, today)}
            for row in detail["recent"]["rows"]:
                if through.get(row["metric"]) and today - dt.timedelta(days=1) > through[row["metric"]]:
                    row["value"] = row["usual"] = None
            if shapes is not None:
                detail["patterns"] = shapes
            conn.execute("insert into analysis_state (ran, detail) values (now(), %s) on conflict (id) do update "
                         "set ran = now(), detail = excluded.detail", (json.dumps(detail),))
    # the journal gets no daily figures and no search terms
    print(json.dumps({k: v for k, v in detail.items() if k not in ("recent", "patterns")}))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
