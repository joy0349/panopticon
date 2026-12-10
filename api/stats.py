"""The Analytics page: statistics over `daily_series` for a chosen span of whole days, worked out
when asked and kept until the hourly analysis runs again. Standard library only.
A counted measure has zeros on days without records (analyze.filled); a measured one has no value."""
import bisect
import datetime as dt
import math
import os
import statistics
import zoneinfo

from dailystats import (METRICS, MIN_SHARED, ODD_SCORE, bh_adjust, detrended, oddness, p_value,
                        pearson, ranks)

TZ = os.environ.get("DEFAULT_TZ", "UTC")
RANGES = {"30": 30, "90": 90, "365": 365, "1095": 1095, "all": None}
FEW = 14        # days before a measure is summarised or compared
TREND = 30      # days before a slope is said
SPARK = 60      # points in a row's small line
LISTED = 15     # strongest pairs
ODD_ROWS = 500
ONE_DAY = dt.timedelta(days=1)
def ordered(keys) -> list[str]:
    """As METRICS lists them, so the matrix and the tables keep related measures together."""
    wanted = set(keys)
    return [k for k in METRICS if k in wanted]


def measure(key: str, days: dict) -> dict:
    label, unit, family, counted, _ = METRICS[key]
    return {"key": key, "label": label, "unit": unit, "family": family, "counted": counted,
            "first": min(days).isoformat() if days else None, "last": max(days).isoformat() if days else None}


def between(days: dict, start: dt.date | None, end: dt.date) -> dict:
    return {d: v for d, v in days.items() if (start is None or d >= start) and d <= end}


def quantile(ordered_values: list[float], q: float) -> float:
    at = (len(ordered_values) - 1) * q
    low = math.floor(at)
    high = min(low + 1, len(ordered_values) - 1)
    return ordered_values[low] + (ordered_values[high] - ordered_values[low]) * (at - low)


def describe(days: dict, counted: bool) -> dict:
    values = sorted(days.values())
    n = len(values)
    if not n:
        return {"n": 0}
    mean = statistics.fmean(values)
    out = {"n": n, "mean": mean, "median": statistics.median(values),
           "sd": statistics.stdev(values) if n > 1 else 0.0, "min": values[0], "max": values[-1],
           "p10": quantile(values, 0.1), "p25": quantile(values, 0.25), "p75": quantile(values, 0.75),
           "p90": quantile(values, 0.9), "total": sum(values) if counted else None, "skew": None}
    pop = statistics.pstdev(values)
    if n > 2 and pop > 0:
        out["skew"] = sum(((v - mean) / pop) ** 3 for v in values) / n
    return out


def slope(days: dict) -> float | None:
    """Least-squares change per 30 days."""
    if len(days) < TREND:
        return None
    x = [d.toordinal() for d in days]
    y = list(days.values())
    mx, my = statistics.fmean(x), statistics.fmean(y)
    sxx = sum((a - mx) ** 2 for a in x)
    return 30 * sum((a - mx) * (b - my) for a, b in zip(x, y)) / sxx if sxx else None


def mann_whitney(a: list[float], b: list[float]) -> tuple[float, float]:
    """(two-sided p, Cliff's delta); a positive delta means `a` tends to be higher."""
    n, m = len(a), len(b)
    both = sorted(a + b)
    place = ranks(a + b)
    u = sum(place[:n]) - n * (n + 1) / 2
    ties, i = 0.0, 0
    while i < len(both):
        j = bisect.bisect_right(both, both[i], i)
        t = j - i
        ties += t ** 3 - t
        i = j
    total = n + m
    var = n * m / 12 * ((total + 1) - ties / (total * (total - 1)))
    delta = 2 * u / (n * m) - 1
    if var <= 0:
        return 1.0, delta
    z = max(0.0, abs(u - n * m / 2) - 0.5) / math.sqrt(var)
    return math.erfc(z / math.sqrt(2)), delta


def versus(now: dict, before: dict) -> dict:
    out = {"n": len(before), "mean": statistics.fmean(before.values()) if before else None,
           "diff": None, "pct": None, "p": None, "delta": None}
    if len(now) >= FEW and len(before) >= FEW:
        mean = statistics.fmean(now.values())
        out["diff"] = mean - out["mean"]
        out["pct"] = out["diff"] / abs(out["mean"]) if out["mean"] else None
        out["p"], out["delta"] = mann_whitney(list(now.values()), list(before.values()))
    return out


def year_earlier(day: dt.date) -> dt.date:
    try:
        return day.replace(year=day.year - 1)
    except ValueError:  # 29 February
        return day.replace(year=day.year - 1, day=28)


def compared_span(start: dt.date | None, end: dt.date, compare: str) -> tuple | None:
    if start is None or compare == "none":
        return None
    if compare == "year":
        return year_earlier(start), year_earlier(end)
    return start - (end - start) - ONE_DAY, start - ONE_DAY


def spark(days: dict, start: dt.date, end: dt.date) -> list:
    """At most SPARK averages across the span; None where a stretch has no value."""
    length = (end - start).days + 1
    parts = min(SPARK, length)
    got: list = [[] for _ in range(parts)]
    for d, v in days.items():
        got[(d - start).days * parts // length].append(v)
    return [round(statistics.fmean(g), 3) if g else None for g in got]


def summary(series: dict, start: dt.date | None, end: dt.date, other: tuple | None) -> list[dict]:
    out = []
    for key in ordered(series):
        days = series[key]
        counted = METRICS[key][3]
        inside = between(days, start, end)
        begin = start or (min(inside) if inside else end)
        row = {**measure(key, days), **describe(inside, counted), "span": (end - begin).days + 1,
               "slope": slope(inside), "spark": spark(inside, begin, end), "versus": None}
        if other:
            row["versus"] = versus(inside, between(days, *other))
        out.append(row)
    return out


def correlate(series: dict, start: dt.date | None, end: dt.date, mode: str, lag: int) -> dict:
    """Rank correlations of every pair with MIN_SHARED days in common. With a lag, `a` is a day
    and `b` is `lag` days after it, so both orders of a pair are separate questions."""
    flat = {}
    for key in ordered(series):
        days = between(series[key], start, end)
        if mode == "detrended":
            days = detrended(days)
        if len(days) >= MIN_SHARED:
            flat[key] = days
    keys = list(flat)
    shift = dt.timedelta(days=lag)
    cells = []
    for i, a in enumerate(keys):
        for j, b in enumerate(keys):
            if (not lag and j <= i) or a == b:
                continue
            xs, ys = [], []
            other = flat[b]
            for d, v in flat[a].items():
                w = other.get(d + shift)
                if w is not None:
                    xs.append(v)
                    ys.append(w)
            if len(xs) < MIN_SHARED:
                continue
            r = pearson(ranks(xs), ranks(ys))
            cells.append({"a": a, "b": b, "r": round(r, 4), "n": len(xs), "p": p_value(r, len(xs))})
    for cell, q in zip(cells, bh_adjust([c["p"] for c in cells])):
        cell["q"] = q
    strong = [c for c in cells if c["q"] <= 0.01 and abs(c["r"]) >= 0.2 and METRICS[c["a"]][2] != METRICS[c["b"]][2]]
    strong.sort(key=lambda c: (-abs(c["r"]), c["a"], c["b"]))
    return {"measures": [measure(k, series[k]) for k in keys], "cells": cells,
            "left_out": [METRICS[k][0] for k in ordered(series) if k not in flat], "strongest": strong[:LISTED]}


def pair(series: dict, a: str, b: str, start: dt.date | None, end: dt.date, mode: str, lag: int) -> list:
    """[day, value of a, value of b `lag` days later] as the matrix sees them."""
    x, y = (between(series.get(k, {}), start, end) for k in (a, b))
    if mode == "detrended":
        x, y = detrended(x), detrended(y)
    shift = dt.timedelta(days=lag)
    return [[d.isoformat(), round(x[d], 3), round(y[d + shift], 3)] for d in sorted(x) if d + shift in y]


def unusual(series: dict, start: dt.date | None, end: dt.date) -> dict:
    """Every day that the Insights feed's rule calls unusual, newest first, and the days on which
    three or more different kinds of measure were."""
    found = []
    for key, days in series.items():
        label, unit, family, _, smallest = METRICS[key]
        if family == "weather":
            continue
        for day in between(days, start, end):
            odd = oddness(days, day, smallest)
            if odd is None:
                continue
            score, mid = odd
            if score >= ODD_SCORE and abs(days[day] - mid) >= smallest:
                found.append({"day": day.isoformat(), "key": key, "label": label, "unit": unit, "family": family,
                              "value": days[day], "usual": mid, "score": round(score, 2)})
    found.sort(key=lambda f: (f["day"], f["score"]), reverse=True)
    by_day: dict = {}
    for f in found:
        by_day.setdefault(f["day"], []).append(f)
    several = [{"day": d, "items": [{"label": f["label"], "high": f["value"] > f["usual"]} for f in got]}
               for d, got in by_day.items() if len({f["family"] for f in got}) >= 3]
    several.sort(key=lambda s: (len(s["items"]), s["day"]), reverse=True)
    return {"total": len(found), "days": found[:ODD_ROWS], "several": several[:20]}


def register(app, pg_dsn: str) -> None:
    import psycopg
    from fastapi import HTTPException

    held: dict = {}  # "series": (stamp, data); other keys: (stamp, answer)

    def load():
        """(stamp, series). The stamp changes when analyze.py has run, or the day has turned."""
        today = dt.datetime.now(zoneinfo.ZoneInfo(TZ)).date()
        with psycopg.connect(pg_dsn) as conn:
            state = conn.execute("select ran from analysis_state").fetchone()
            stamp = (state[0] if state else None, today)
            kept = held.get("series")
            if kept and kept[0] == stamp:
                return kept
            series: dict = {}
            for metric, day, value in conn.execute(
                    "select metric, day, value from daily_series where day < %s order by metric, day", (today,)):
                if metric in METRICS:
                    series.setdefault(metric, {})[day] = value
        held.clear()
        held["series"] = (stamp, series)
        return held["series"]

    def cached(stamp, key, make):
        kept = held.get(key)
        if kept and kept[0] == stamp:
            return kept[1]
        answer = make()
        if len(held) > 60:
            for old in [k for k in list(held) if k != "series"]:
                held.pop(old, None)
        held[key] = (stamp, answer)
        return answer

    def date_of(text: str) -> dt.date:
        try:
            day = dt.date.fromisoformat(text)
        except ValueError:
            raise HTTPException(400, "dates are YYYY-MM-DD")
        if day.year < 2000:
            raise HTTPException(400, "dates start in 2000")
        return day

    def span(stamp, range_: str, first: str, last: str) -> tuple:
        """(start or None for everything, end). Own dates win over the range; only whole days."""
        yesterday = stamp[1] - ONE_DAY
        if first or last:
            end = min(date_of(last), yesterday) if last else yesterday
            start = date_of(first) if first else None
            if start and start > end:
                raise HTTPException(400, "the start is after the end")
            return start, end
        if range_ not in RANGES:
            raise HTTPException(400, "range is 30, 90, 365, 1095 or all")
        length = RANGES[range_]
        return (stamp[1] - dt.timedelta(days=length) if length else None), yesterday

    def check(mode: str, lag: int) -> None:
        if mode not in ("detrended", "raw") or lag not in (0, 1, 2):
            raise HTTPException(400, "mode is detrended or raw, lag is 0, 1 or 2")

    def spelled(start, end) -> dict:
        return {"from": start.isoformat() if start else None, "to": end.isoformat()}

    @app.get("/api/stats/summary")
    def stats_summary(range: str = "365", first: str = "", last: str = "", compare: str = "prev",
                      b_first: str = "", b_last: str = ""):
        if compare not in ("prev", "year", "none", "custom"):
            raise HTTPException(400, "compare is prev, year, none or custom")
        stamp, series = load()
        start, end = span(stamp, range, first, last)
        if compare == "custom":
            if not (b_first and b_last):
                raise HTTPException(400, "both dates of the second period are needed")
            other = span(stamp, range, b_first, b_last)
        else:
            other = compared_span(start, end, compare)
        return cached(stamp, ("summary", start, end, other), lambda: {
            **spelled(start, end), "compared": spelled(*other) if other else None,
            "measures": summary(series, start, end, other)})

    @app.get("/api/stats/series")
    def stats_series(metrics: str, range: str = "365", first: str = "", last: str = "", compare: str = "none"):
        keys = [k for k in metrics.split(",") if k in METRICS][:2]
        if not keys or compare not in ("prev", "year", "none"):
            raise HTTPException(400, "a known measure is needed")
        stamp, series = load()
        start, end = span(stamp, range, first, last)
        other = compared_span(start, end, compare)

        def values(key, a, b):
            return [[d.isoformat(), v] for d, v in sorted(between(series.get(key, {}), a, b).items())]

        return {**spelled(start, end), "compared": spelled(*other) if other else None,
                "series": [{**measure(k, series.get(k, {})), "values": values(k, start, end),
                            "before": values(k, *other) if other else []} for k in keys]}

    @app.get("/api/stats/correlations")
    def stats_correlations(range: str = "365", first: str = "", last: str = "", mode: str = "detrended", lag: int = 0):
        check(mode, lag)
        stamp, series = load()
        start, end = span(stamp, range, first, last)
        return cached(stamp, ("correlations", start, end, mode, lag),
                      lambda: {**spelled(start, end), **correlate(series, start, end, mode, lag)})

    @app.get("/api/stats/pair")
    def stats_pair(a: str, b: str, range: str = "365", first: str = "", last: str = "", mode: str = "detrended",
                   lag: int = 0):
        check(mode, lag)
        if a not in METRICS or b not in METRICS:
            raise HTTPException(400, "unknown measure")
        stamp, series = load()
        start, end = span(stamp, range, first, last)
        points = pair(series, a, b, start, end, mode, lag)
        r = pearson(ranks([p[1] for p in points]), ranks([p[2] for p in points])) if len(points) >= MIN_SHARED else None
        return {**spelled(start, end), "a": measure(a, series.get(a, {})), "b": measure(b, series.get(b, {})),
                "points": points, "r": r, "p": p_value(r, len(points)) if r is not None else None}

    @app.get("/api/stats/unusual")
    def stats_unusual(range: str = "365", first: str = "", last: str = ""):
        stamp, series = load()
        start, end = span(stamp, range, first, last)
        return cached(stamp, ("unusual", start, end), lambda: {**spelled(start, end), **unusual(series, start, end)})
