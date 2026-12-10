"""Trips: runs of days spent far from everywhere the track usually is. Pure arithmetic over the
location points; analyze.py stores the result. "Usually" is any area with two weeks of days in it,
so two homes (say, school and family) both count as home."""
import datetime as dt
import math
import statistics

BASE_RADIUS_KM = 40   # days whose middle falls within this of each other are the same area
BASE_DAYS = 14        # an area seen on this many days is somewhere usual
AWAY_KM = 80          # nearer than this to a usual area is not a trip
GAP_DAYS = 3          # away days this far apart, with nothing from home between, are one trip


def km(a: tuple, b: tuple) -> float:
    """Between two (lat, lon)."""
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b[1] - a[1]) / 2) ** 2
    return 12742 * math.asin(math.sqrt(min(1.0, h)))


def middle(points: list[tuple]) -> tuple:
    return statistics.median(p[0] for p in points), statistics.median(p[1] for p in points)


def bases(days: dict) -> list[tuple]:
    """`days`: {date: [(lat, lon)]}."""
    clusters: list[list[tuple]] = []
    for d in sorted(days):
        m = middle(days[d])
        for c in clusters:
            if km(c[0], m) <= BASE_RADIUS_KM:
                c.append(m)
                break
        else:
            clusters.append([m])
    return [middle(c) for c in clusters if len(c) >= BASE_DAYS]


def find(days: dict, today: dt.date) -> list[dict]:
    usual = bases(days)
    if not usual:
        return []  # not enough track to know what home is
    out: list[dict] = []
    current = None
    for d in sorted(days):
        far = [p for p in days[d] if min(km(p, b) for b in usual) > AWAY_KM]
        if len(far) * 2 <= len(days[d]):  # mostly near home: whatever trip was open has ended
            current = None
            continue
        if current is None or (d - current["end"]).days > GAP_DAYS:
            current = {"start": d, "end": d, "seen": 0, "points": [], "km": 0.0}
            out.append(current)
        current["end"] = d
        current["seen"] += 1
        current["points"].append(middle(far))
        current["km"] = max(current["km"], max(min(km(p, b) for b in usual) for p in far))
    for t in out:
        t["lat"], t["lon"] = middle(t.pop("points"))
        t["km"] = round(t["km"])
        t["open"] = (today - t["end"]).days <= 1
    return out


def named(trip: dict, photos: list[tuple], most: int = 3) -> str | None:
    """The towns the trip's own photos were taken in. `photos`: (date, lat, lon, place name)."""
    count: dict = {}
    for d, lat, lon, name in photos:
        if name and trip["start"] <= d <= trip["end"] and km((lat, lon), (trip["lat"], trip["lon"])) <= 300:
            count[name] = count.get(name, 0) + 1
    return "; ".join(sorted(count, key=lambda n: (-count[n], n))[:most]) or None
