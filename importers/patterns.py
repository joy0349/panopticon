"""Shapes derived from records already held: when the person's day starts and ends, how regular
their sleep is, and which search and viewing interests rose or faded. Arithmetic on this machine
only. Run by analyze.py, which stores the result for the Patterns page."""
import datetime as dt
import math
import re
import statistics

DAY_STARTS = 4        # a day runs from 4 AM to 4 AM: 1 AM belongs to the evening before
ENOUGH = 5            # actions before a day says anything about when it began and ended
# things the person did themself; ads, store and analytics records are not
# an advert shown on YouTube is also recorded as "Watched <title>", but without a channel
NOT_ADVERT = "(lower(product) <> 'youtube' or detail is not null)"
ACTIONS = ("search", "youtube", "chrome", "maps", "images", "gemini apps", "instagram like",
           "instagram story view", "instagram story like", "instagram saved")
RECENT = 90           # days: the chart of single days
FEW = 5               # a month with fewer days than this has no typical day
JOINED = dt.timedelta(minutes=60)  # sleep records closer than this are one night
MAIN_SLEEP = 3.0      # hours: shorter is a nap


# ---------- the shape of a day ----------
def day_shape(stamps, zone: dt.tzinfo) -> dict:
    """{day: {first, last, late}}: hours on the wall clock (past midnight counts on from 24) and
    how many actions fell after midnight."""
    days: dict = {}
    for t in stamps:
        local = t.astimezone(zone)
        hour = local.hour + local.minute / 60
        day = local.date()
        if hour < DAY_STARTS:
            hour, day = hour + 24, day - dt.timedelta(days=1)
        days.setdefault(day, []).append(hour)
    return {d: {"first": min(h), "last": max(h), "late": sum(x >= 24 for x in h)}
            for d, h in days.items() if len(h) >= ENOUGH}


def add_quiet(shape: dict) -> dict:
    """Hours between a day's last action and the next day's first."""
    for day, v in shape.items():
        after = shape.get(day + dt.timedelta(days=1))
        gap = after["first"] + 24 - v["last"] if after else None
        v["quiet"] = gap if gap is not None and 2 <= gap <= 18 else None
    return shape


# ---------- sleep ----------
def nights(rows, zone: dt.tzinfo) -> dict:
    """{wake day: {bed, wake, hours, mid}} for the longest sleep ending each day. `bed` counts from
    the midnight before, so 23.5 is 11:30 PM and 25 is 1 AM; `wake` is the wake day's own clock.
    Records of several devices over the same time count once."""
    blocks: list = []  # [start, end, asleep seconds]
    for a, b in sorted(rows):
        if blocks and a - blocks[-1][1] <= JOINED:
            last = blocks[-1]
            if b > last[1]:
                last[2] += (b - max(a, last[1])).total_seconds()
                last[1] = b
        else:
            blocks.append([a, b, (b - a).total_seconds()])
    out: dict = {}
    for a, b, asleep in blocks:
        start, end = a.astimezone(zone).replace(tzinfo=None), b.astimezone(zone).replace(tzinfo=None)
        day, hours = end.date(), asleep / 3600
        if not MAIN_SLEEP <= hours <= 18 or (day in out and out[day]["hours"] >= hours):
            continue
        midnight = dt.datetime.combine(day, dt.time())
        bed = (start - midnight).total_seconds() / 3600 + 24
        wake = (end - midnight).total_seconds() / 3600
        out[day] = {"bed": bed, "wake": wake, "hours": hours, "mid": (bed - 24 + wake) / 2}
    return out


def spread(values: list) -> float | None:
    """How much a clock time moves from night to night, in minutes (standard deviation)."""
    return statistics.pstdev(values) * 60 if len(values) >= 7 else None


def add_spread(found: dict, window: int = 14) -> dict:
    for day, v in found.items():
        around = [found[d]["mid"] for d in (day - dt.timedelta(days=i) for i in range(window)) if d in found]
        v["spread"] = spread(around)
    return found


def middle(values: list) -> float | None:
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


def between(days: dict, first: dt.date, last: dt.date) -> list:
    return [v for d, v in days.items() if first <= d <= last]


def compared(days: dict, keys: tuple, length: int = 30) -> dict | None:
    """The latest `length` days against the year before them, from the newest day there is."""
    if not days:
        return None
    end = max(days)
    start = end - dt.timedelta(days=length - 1)
    now, before = between(days, start, end), between(days, start - dt.timedelta(days=365), start - dt.timedelta(days=1))
    return {"through": end.isoformat(), "days": len(now), "before_days": len(before),
            "now": {k: middle([v.get(k) for v in now]) for k in keys},
            "usual": {k: middle([v.get(k) for v in before]) for k in keys}}


def sleep_figures(found: dict) -> dict | None:
    out = compared(found, ("bed", "wake", "hours"))
    if out is None:
        return None
    end = max(found)
    start = end - dt.timedelta(days=29)
    out["now"]["spread"] = spread([v["mid"] for v in between(found, start, end)])
    out["usual"]["spread"] = spread([v["mid"] for v in between(found, start - dt.timedelta(days=365), start - dt.timedelta(days=1))])
    quarter = [(d, v["mid"]) for d, v in found.items() if d > end - dt.timedelta(days=90)]
    free = [m for d, m in quarter if d.weekday() >= 5]  # woke on Saturday or Sunday
    work = [m for d, m in quarter if d.weekday() < 5]
    out["weekend_shift"] = (middle(free) - middle(work)) * 60 if len(free) >= 4 and len(work) >= 8 else None
    usual = middle([v["hours"] for v in between(found, end - dt.timedelta(days=364), end)])
    week = between(found, end - dt.timedelta(days=6), end)
    out["week"] = {"nights": len(week), "usual_hours": usual, "short": sum(usual - v["hours"] for v in week)}
    return out


# ---------- series for charts ----------
def monthly(days: dict, keys: tuple) -> list:
    """One row a month from the first to the last with enough days: the median of each figure;
    thin and empty months stay empty."""
    if not days:
        return []
    by: dict = {}
    for d, v in days.items():
        by.setdefault(d.replace(day=1), []).append(v)
    full = [m for m, rows in by.items() if len(rows) >= FEW]
    if not full:
        return []
    out, at = [], min(full)
    while at <= max(full):
        rows = by.get(at, [])
        used = rows if len(rows) >= FEW else []
        out.append({"date": at.isoformat(), "days": len(rows), **{k: rounded(middle([r.get(k) for r in used])) for k in keys}})
        at = (at + dt.timedelta(days=32)).replace(day=1)
    return out


def daily(days: dict, keys: tuple, length: int = RECENT) -> list:
    if not days:
        return []
    end = max(days)
    return [{"date": d.isoformat(), **{k: rounded(days.get(d, {}).get(k)) for k in keys}}
            for d in (end - dt.timedelta(days=i) for i in range(length - 1, -1, -1))]


def rounded(v):
    return None if v is None else round(v, 2)


# ---------- interests ----------
STOP = frozenset("""a about after again all also am an and any are as at be because been before being best but by can could
did do does doing down during each episode ever few for from full further get gets got had has have having he her here hers
him his how i if in into is it its just like made make makes me more most my near new no nor not now of off official on
once one only or other our out over own part really same she should so some such than that the their them then there these
they this those through to too top two under until up use using very video was way we were what when where which while who
whom why will with would you your yours shorts short ft feat com www http https watch watched searched removed day first
last vs review guide tutorial free live time can't don't it's i'm""".split())
WORD = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)?")


def terms(product: str, title: str) -> set:
    """Words and word pairs of one search or one watched title."""
    for lead in ("Searched for ", "Watched "):
        if title.startswith(lead):
            title = title[len(lead):]
            break
    else:
        return set()
    if title.startswith("http") or title.startswith("a video that has been removed"):
        return set()
    words = WORD.findall(title.lower().replace("’", "'"))
    keep = [len(w) >= 3 and w not in STOP and len(w) <= 30 for w in words]
    out = {w for w, k in zip(words, keep) if k}
    out |= {f"{words[i]} {words[i + 1]}" for i in range(len(words) - 1) if keep[i] and keep[i + 1]}
    return out


def pick(candidates: list, seen: dict, most: int = 12) -> list:
    """The best scored, leaving out a term that is mostly the same days as one already picked and
    shares a word with it ("apex", "legends", "apex legends")."""
    out: list = []
    for score, term, row in sorted(candidates, key=lambda c: (-c[0], -len(c[1]), c[1])):
        words, days = set(term.split()), seen[term]
        if any(words & set(o.split()) and len(days & seen[o]) >= 0.6 * min(len(days), len(seen[o])) for o, _ in out):
            continue
        out.append((term, row))
        if len(out) == most:
            break
    return [{"term": t, **row} for t, row in out]


def interests(items, recent: int = RECENT, base: int = 365) -> dict | None:
    """`items`: (day, product, title). A term is counted once a day, and measured as the share of
    days with any search or video on which it appears, so a gap in the records is not a fade."""
    days: dict = {}   # term -> days
    active: set = set()
    for day, product, title in items:
        found = terms(product, title)
        if found:
            active.add(day)
        for t in found:
            days.setdefault(t, set()).add(day)
    if not active:
        return None
    end = max(active)
    start = end - dt.timedelta(days=recent - 1)
    floor = start - dt.timedelta(days=base)
    now_active = sum(d >= start for d in active)
    base_active = sum(floor <= d < start for d in active)
    rising, new, faded, recent_days, base_seen = [], [], [], {}, {}
    for term, got in days.items():
        if len(got) < 4:
            continue
        a = {d for d in got if d >= start}
        b = {d for d in got if floor <= d < start}
        now, usual = len(a) / max(now_active, 1), len(b) / max(base_active, 1)
        row = {"days": len(a), "before": len(b), "now": round(100 * now, 1), "usual": round(100 * usual, 1)}
        if len(a) >= 4 and not any(d < start for d in got):
            recent_days[term] = a
            new.append((len(a), term, row))
        elif len(a) >= 5 and usual > 0 and now >= 2 * usual:
            recent_days[term] = a
            rising.append((now - usual, term, row))
        elif len(b) >= 15 and now <= usual / 3:
            base_seen[term] = b
            faded.append((usual - now, term, row))

    years: dict = {}
    for d in active:
        years[d.year] = years.get(d.year, 0) + 1
    by_year = []
    for year in sorted(years, reverse=True)[:6]:
        scored, seen = [], {}
        for term, got in days.items():
            mine = {d for d in got if d.year == year}
            if len(mine) < 8:
                continue
            lift = (len(mine) / years[year]) / (len(got) / len(active))
            if lift > 1.3:
                seen[term] = mine
                scored.append((len(mine) * math.log(lift), term, {"days": len(mine)}))
        if scored:
            by_year.append({"year": year, "active": years[year], "terms": pick(scored, seen, 10)})
    return {"through": end.isoformat(), "from": start.isoformat(), "active": now_active, "before_active": base_active,
            "rising": pick(rising, recent_days), "new": pick(new, recent_days), "faded": pick(faded, base_seen), "years": by_year}


# ---------- reading the records ----------
def collect(conn, gold_db: str, zone: dt.tzinfo) -> dict:
    """Everything for the Patterns page. `conn`: portal database."""
    stamps = []
    for sql, args in (("select ts from messages where direction = 'out'", None),
                      ("select ts from calls where direction = 'out'", None),
                      ("select ts from emails where direction = 'sent'", None),
                      ("select ts from ai_messages where role = 'user' and ts is not null", None),
                      (f"select ts from activity where lower(product) = any(%s) and {NOT_ADVERT}", (list(ACTIONS),))):
        stamps += [r[0] for r in conn.execute(sql, args).fetchall()]
    problem = None
    try:
        import duckdb

        gold = duckdb.connect(gold_db, read_only=True)
        try:
            stamps += [r[0].replace(tzinfo=dt.timezone.utc) if r[0].tzinfo is None else r[0] for r in gold.execute(
                "select timestamp_utc from silver_emails where direction = 'sent' and not is_spam and not is_trash").fetchall()]
        finally:
            gold.close()
    except Exception as exc:
        problem = f"sent Proton mail left out of day shape ({type(exc).__name__})"
    shape = add_quiet(day_shape(stamps, zone))
    slept = add_spread(nights(conn.execute(
        "select start_ts, end_ts from health_samples where type = 'sleep' and end_ts > start_ts").fetchall(), zone))
    titles = ((ts.astimezone(zone).date(), product, title) for ts, product, title in conn.execute(
        "select ts, lower(product), title from activity where lower(product) in ('search', 'youtube') "
        f"and (starts_with(title, 'Searched for ') or starts_with(title, 'Watched ')) and {NOT_ADVERT}").fetchall())
    day_keys, night_keys = ("first", "last", "late", "quiet"), ("bed", "wake", "hours", "spread")
    figures = compared(shape, day_keys)
    if figures:  # how often the day ran past midnight
        end = dt.date.fromisoformat(figures["through"])
        for name, first, last in (("now", end - dt.timedelta(days=29), end), ("usual", end - dt.timedelta(days=394), end - dt.timedelta(days=30))):
            rows = between(shape, first, last)
            figures[name]["past_midnight"] = 100 * sum(r["late"] > 0 for r in rows) / len(rows) if rows else None
    return {"problem": problem,
            "day": {"figures": figures, "daily": daily(shape, day_keys), "monthly": monthly(shape, day_keys)},
            "sleep": {"figures": sleep_figures(slept), "daily": daily(slept, night_keys), "monthly": monthly(slept, night_keys)},
            "interests": interests(titles)}
