"""The Health page: trends from `daily_series` (built hourly by importers/analyze.py, so a day
described by several sources is counted once), plus nights, workouts and weight from the samples."""
import datetime as dt
import os
import zoneinfo

TZ = os.environ.get("DEFAULT_TZ", "UTC")
# metric in daily_series: (title, unit, group, mark)
MEASURES = (
    ("steps", "Steps", "", "Movement", "bar"),
    ("distance_km", "Distance on foot", "km", "Movement", "bar"),
    ("active_min", "Active time", "min", "Movement", "bar"),
    ("exercise_min", "Exercise", "min", "Movement", "bar"),
    ("sleep_h", "Sleep", "h", "Sleep and recovery", "bar"),
    ("sleep_score", "Sleep score", "", "Sleep and recovery", "line"),
    ("energy_score", "Energy score", "", "Sleep and recovery", "line"),
    ("resting_hr", "Resting heart rate (estimated)", "bpm", "Heart and body", "line"),
    ("blood_oxygen", "Blood oxygen", "%", "Heart and body", "line"),
    ("skin_temp", "Skin temperature", "°C", "Heart and body", "line"),
)
RANGES = {"30": (30, "day"), "90": (90, "day"), "365": (365, "week"), "all": (None, "month")}
STAGES = ("deep", "light", "rem", "awake")
NIGHTS = 14
WORKOUTS = 20


def bucket_of(day: dt.date, size: str) -> dt.date:
    if size == "week":
        return day - dt.timedelta(days=day.weekday())
    return day.replace(day=1) if size == "month" else day


def next_bucket(day: dt.date, size: str) -> dt.date:
    if size == "month":
        return (day.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    return day + dt.timedelta(days=7 if size == "week" else 1)


def mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def summarise(days: dict, first: dt.date | None, last: dt.date, size: str) -> dict:
    """`days` is {date: value}. Each point is the daily average of its bucket over the days that
    have a value; a bucket without any is null, so gaps stay visible."""
    inside = {d: v for d, v in days.items() if (first is None or d >= first) and d <= last}
    if not inside:
        newest = max(days) if days else None
        return {"points": [], "average": None, "before": None, "latest": None,
                "last_seen": newest.isoformat() if newest else None}
    grouped: dict = {}
    for d, v in inside.items():
        grouped.setdefault(bucket_of(d, size), []).append(v)
    points, at = [], bucket_of(first or min(inside), size)
    while at <= last:
        got = grouped.get(at, [])
        points.append({"date": at.isoformat(), "value": round(mean(got), 2) if got else None, "days": len(got)})
        at = next_bucket(at, size)
    before = None
    if first is not None:
        span = last - first + dt.timedelta(days=1)
        before = mean([v for d, v in days.items() if first - span <= d < first])
    newest = max(inside)
    return {"points": points, "average": mean(list(inside.values())), "before": before,
            "latest": {"date": newest.isoformat(), "value": inside[newest]}, "last_seen": newest.isoformat()}


def nights(rows: list[dict], zone: dt.tzinfo, most: int = NIGHTS) -> list[dict]:
    """Minutes per stage for each wake-up day, newest first. Where records of one day overlap (the
    watch and the ring both saw it), the longest wins."""
    by_day: dict = {}
    for r in rows:
        by_day.setdefault(r["end_ts"].astimezone(zone).date(), []).append(r)
    out = []
    for day in sorted(by_day, reverse=True)[:most]:
        kept: list = []
        for r in sorted(by_day[day], key=lambda r: r["end_ts"] - r["start_ts"], reverse=True):
            if all(r["end_ts"] <= k["start_ts"] or r["start_ts"] >= k["end_ts"] for k in kept):
                kept.append(r)
        minutes = dict.fromkeys(STAGES, 0.0)
        for r in kept:
            for session in (r["data"] or {}).get("sessions") or []:
                for stage in session.get("stages") or []:
                    if len(stage) == 3 and stage[2] in minutes:
                        minutes[stage[2]] += max(0, stage[1] - stage[0]) / 60
        # the times are the longest sleep's; naps count towards the stages only
        out.append({"date": day.isoformat(), "start": kept[0]["start_ts"], "end": kept[0]["end_ts"], "naps": len(kept) - 1,
                    "stages": {k: round(v) for k, v in minutes.items()}})
    return out


def workout(row: dict) -> dict:
    data = row["data"] or {}
    sessions = data.get("sessions") or []

    def total(key):
        got = [s[key] for s in sessions if isinstance(s.get(key), (int, float))]
        if not got and isinstance(data.get(key), (int, float)):
            got = [data[key]]
        return sum(got) if got else None

    rates = [s["mean_heart_rate"] for s in sessions if isinstance(s.get("mean_heart_rate"), (int, float))]
    distance = total("distance_m")
    kind = data.get("exercise") or data.get("sport") or "exercise"
    return {"start": row["start_ts"], "source": row["source"], "kind": str(kind).replace("_", " ").lower(),
            "minutes": round((row["end_ts"] - row["start_ts"]).total_seconds() / 60),
            "km": round(distance / 1000, 2) if distance else None,
            "kcal": round(total("calories_kcal") or total("calories") or 0) or None,
            "bpm": round(mean(rates)) if rates else None}


def register(app, pg_dsn: str) -> None:
    import psycopg
    from fastapi import HTTPException
    from psycopg.rows import dict_row

    @app.get("/api/health")
    def health(range: str = "90"):
        if range not in RANGES:
            raise HTTPException(400, "range is 30, 90, 365 or all")
        length, size = RANGES[range]
        zone = zoneinfo.ZoneInfo(TZ)
        today = dt.datetime.now(zone).date()
        last = today - dt.timedelta(days=1)  # whole days only, as in daily_series
        first = today - dt.timedelta(days=length) if length else None
        since = dt.datetime.combine(first or dt.date(2000, 1, 1), dt.time(), zone)
        with psycopg.connect(pg_dsn, row_factory=dict_row) as conn:
            series: dict = {}
            for r in conn.execute("select metric, day, value from daily_series where metric = any(%s)",
                                  ([m[0] for m in MEASURES],)):
                series.setdefault(r["metric"], {})[r["day"]] = r["value"]
            sleep = conn.execute(
                "select start_ts, end_ts, data from health_samples where type = 'sleep' and end_ts > start_ts "
                "and end_ts >= %s order by end_ts desc limit 120", (since,)).fetchall()
            exercise = conn.execute(
                "select source, start_ts, end_ts, data from health_samples where type = 'exercise' and start_ts >= %s "
                "and end_ts > start_ts and end_ts - start_ts < interval '12 hours' order by start_ts desc limit %s",
                (since, WORKOUTS)).fetchall()
            body = conn.execute(
                "select start_ts, value, case when jsonb_typeof(data->'body_fat_pct') = 'number' "
                "then (data->>'body_fat_pct')::float8 end as fat from health_samples "
                "where type = 'body_composition' and value > 0 and start_ts >= %s order by start_ts", (since,)).fetchall()
            newest = conn.execute("select max(start_ts) as t from health_samples where source = 'samsung-health'").fetchone()["t"]
        return {
            "range": range, "bucket": size, "newest_sample": newest,
            "stale": bool(newest and today - newest.astimezone(zone).date() > dt.timedelta(days=1)),
            "measures": [{"key": key, "title": title, "unit": unit, "group": group, "mark": mark,
                          **summarise(series.get(key, {}), first, last, size)}
                         for key, title, unit, group, mark in MEASURES],
            "nights": nights(sleep, zone),
            "workouts": [workout(r) for r in exercise],
            "body": [{"date": r["start_ts"].astimezone(zone).date().isoformat(), "weight": round(r["value"], 1),
                      "fat": round(r["fat"], 1) if r["fat"] else None} for r in body],
        }
