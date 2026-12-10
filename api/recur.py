"""Which days a repeating calendar event falls on. The part of RFC 5545 RRULE that calendars
actually write: FREQ, INTERVAL, BYDAY (with an ordinal for months), BYMONTHDAY, COUNT, UNTIL, WKST.
Cancelled single occurrences (EXDATE) are not stored by the importer, so they still show."""
import calendar
import datetime as dt
import re

WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
DAY_RE = re.compile(r"^([+-]?\d{1,2})?(MO|TU|WE|TH|FR|SA|SU)$")
MOST = 5000  # occurrences walked for COUNT


def parse(rule: str) -> dict:
    out = {}
    for part in (rule or "").upper().removeprefix("RRULE:").split(";"):
        key, _, value = part.partition("=")
        if value:
            out[key] = value
    return out


def _until(value: str) -> dt.date | None:
    try:
        return dt.datetime.strptime(value[:8], "%Y%m%d").date()
    except ValueError:
        return None


def _numbers(value: str) -> list[int]:
    return [int(x) for x in value.split(",") if x.lstrip("+-").isdigit()]


def _matches(start: dt.date, day: dt.date, r: dict) -> bool:
    freq = r.get("FREQ")
    step = max(1, int(r["INTERVAL"])) if r.get("INTERVAL", "").isdigit() else 1
    days = [m.groups() for x in r.get("BYDAY", "").split(",") if (m := DAY_RE.match(x))]
    if freq == "DAILY":
        return (day - start).days % step == 0 and (not days or any(WEEKDAYS[day.weekday()] == d for _, d in days))
    if freq == "WEEKLY":
        first = WEEKDAYS.index(r["WKST"]) if r.get("WKST") in WEEKDAYS else 0
        week = lambda d: d - dt.timedelta(days=(d.weekday() - first) % 7)
        wanted = [d for _, d in days] or [WEEKDAYS[start.weekday()]]
        return (week(day) - week(start)).days // 7 % step == 0 and WEEKDAYS[day.weekday()] in wanted
    if freq == "MONTHLY":
        if ((day.year - start.year) * 12 + day.month - start.month) % step:
            return False
        length = calendar.monthrange(day.year, day.month)[1]
        if days:
            forward, backward = (day.day - 1) // 7 + 1, -((length - day.day) // 7 + 1)
            return any(WEEKDAYS[day.weekday()] == d and (n is None or int(n) in (forward, backward)) for n, d in days)
        wanted = _numbers(r.get("BYMONTHDAY", "")) or [start.day]
        return day.day in wanted or day.day - length - 1 in wanted
    if freq == "YEARLY":
        return (day.year - start.year) % step == 0 and (day.month, day.day) == (start.month, start.day)
    return False


def occurs(start: dt.date, rule: str, day: dt.date) -> bool:
    r = parse(rule)
    if day < start or not r.get("FREQ"):
        return False
    if (until := _until(r.get("UNTIL", ""))) and day > until:
        return False
    if day != start and not _matches(start, day, r):
        return False
    if r.get("COUNT", "").isdigit():
        seen, at = 1, start  # the first occurrence counts
        while at < day and seen <= MOST:
            at += dt.timedelta(days=1)
            if _matches(start, at, r):
                seen += 1
        return seen <= int(r["COUNT"])
    return True


def on(events: list[dict], day: dt.date, zone: dt.tzinfo) -> list[dict]:
    """The occurrences on `day` of events that repeat, moved to that day at the same local time."""
    out = []
    for e in events:
        local = e["start_ts"].astimezone(zone)
        if e["all_day"]:  # midnight of its own date, whatever zone it was written in
            local = (e["start_ts"].astimezone(dt.timezone.utc) + dt.timedelta(hours=12)).astimezone(dt.timezone.utc)
        if not occurs(local.date(), e["rrule"], day):
            continue
        shift = day - local.date()
        moved = lambda t: t and (t.astimezone(zone) + shift).astimezone(dt.timezone.utc)
        out.append({**{k: v for k, v in e.items() if k != "rrule"}, "start_ts": moved(e["start_ts"]),
                    "end_ts": moved(e["end_ts"]), "recurring": True})
    return out
