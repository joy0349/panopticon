"""How much there is of each kind of thing, hour by hour, for the zoomed-out timeline.

Things that last (stays, sleep, screen time) count the minutes of each bucket they cover; things that
happen at a moment (messages, mail, photos) are counted. Buckets follow the viewer's wall clock."""
import datetime as dt

import activitywatch
import recur

MOST_DAYS = 92
LASTING = ("sleep", "place", "calendar", "desktop", "mobile", "watched")
UTC = dt.timezone.utc


def step_hours(days: int) -> int:
    """Hourly up to a month, three-hourly beyond. Raises ValueError."""
    if not 1 <= days <= MOST_DAYS:
        raise ValueError(f"at most {MOST_DAYS} days")
    return 1 if days <= 31 else 3


class Grid:
    def __init__(self, first: dt.date, last: dt.date, zone: dt.tzinfo, step: int):
        self.zone, self.step = zone, step
        self.start = dt.datetime.combine(first, dt.time(), zone).astimezone(UTC)
        self.end = dt.datetime.combine(last + dt.timedelta(days=1), dt.time(), zone).astimezone(UTC)
        self.kinds: dict = {}

    def bucket(self, t: dt.datetime) -> dt.datetime:
        """The local wall-clock start of the bucket holding `t`."""
        local = t.astimezone(self.zone)
        return local.replace(hour=local.hour - local.hour % self.step, minute=0, second=0, microsecond=0)

    def _add(self, kind: str, key: dt.datetime, value: float) -> None:
        found = self.kinds.setdefault(kind, {})
        found[key] = found.get(key, 0) + value

    @staticmethod
    def utc(t: dt.datetime) -> dt.datetime:
        # the analytics database keeps UTC without saying so
        return t.replace(tzinfo=UTC) if t.tzinfo is None else t.astimezone(UTC)

    def moment(self, kind: str, t: dt.datetime | None) -> None:
        if t is not None and self.start <= (t := self.utc(t)) < self.end:
            self._add(kind, self.bucket(t), 1)

    def span(self, kind: str, a: dt.datetime, b: dt.datetime) -> None:
        at, stop = max(self.utc(a), self.start), min(self.utc(b), self.end)
        while at < stop:
            key = self.bucket(at)
            edge = (key + dt.timedelta(hours=self.step)).astimezone(UTC)
            if edge <= at:  # the repeated hour when clocks go back
                edge = at + dt.timedelta(hours=1)
            upto = min(edge, stop)
            self._add(kind, key, (upto - at).total_seconds() / 60)
            at = upto

    def result(self) -> dict:
        return {kind: [[key.isoformat(), round(v, 1)] for key, v in sorted(found.items(), key=lambda kv: self.utc(kv[0]))]
                for kind, found in self.kinds.items()}


def build(conn, gold, first: dt.date, last: dt.date, zone: dt.tzinfo) -> dict:
    """`conn` gives rows as dicts; `gold(sql, params)` reads the analytics database, None if it cannot."""
    days = (last - first).days + 1
    grid = Grid(first, last, zone, step_hours(days))
    window = {"a": grid.start, "b": grid.end}
    each = lambda sql: conn.execute(sql, window).fetchall()

    for r in each("select start_ts, end_ts from visits where start_ts < %(b)s and end_ts > %(a)s"):
        grid.span("place", r["start_ts"], r["end_ts"])
    for r in each("select start_ts, end_ts from health_samples where type = 'sleep' and start_ts < %(b)s and end_ts > %(a)s"):
        grid.span("sleep", r["start_ts"], r["end_ts"])

    events = each("select distinct on (start_ts, summary) start_ts, end_ts, summary from calendar_events "
                  "where rrule is null and not all_day and start_ts < %(b)s and coalesce(end_ts, start_ts) >= %(a)s "
                  "order by start_ts, summary")
    repeating = each("select distinct on (start_ts, summary) start_ts, end_ts, all_day, summary, rrule "
                     "from calendar_events where rrule is not null and not all_day and start_ts < %(b)s "
                     "order by start_ts, summary limit 2000")
    seen = {(e["start_ts"], e["summary"]) for e in events}
    for n in range(days):
        for e in recur.on(repeating, first + dt.timedelta(days=n), zone):
            if (e["start_ts"], e["summary"]) not in seen:
                seen.add((e["start_ts"], e["summary"]))
                events.append(e)
    for e in events:
        # an event without an end still has to show
        end = e["end_ts"] if e["end_ts"] and e["end_ts"] > e["start_ts"] else e["start_ts"] + dt.timedelta(minutes=30)
        grid.span("calendar", e["start_ts"], end)

    # screen time a day at a time: matching windows to presence grows with the square of the events
    by_day: dict = {}
    for e in activitywatch.rows(conn, grid.start, grid.end):
        by_day.setdefault(e["start"].astimezone(zone).date(), []).append(e)
    for found in by_day.values():
        for kind, wanted in (("desktop", ("window", "afk")), ("mobile", ("phone",))):
            spans = activitywatch.active([e for e in found if e["kind"] in wanted])
            for a, b in activitywatch.union([(a, b) for *_, a, b in spans]):
                grid.span(kind, a, b)

    for r in each("select played_at, watched_s from watched where played_at >= %(a)s and played_at < %(b)s"):
        grid.span("watched", r["played_at"], r["played_at"] + dt.timedelta(seconds=max(60, r["watched_s"] or 0)))
    for kind, sql in (
            ("message", "select ts as t from messages where ts >= %(a)s and ts < %(b)s"),
            ("message", "select ts as t from calls where ts >= %(a)s and ts < %(b)s"),
            ("web", "select ts as t from activity where ts >= %(a)s and ts < %(b)s and source <> 'spotify'"),
            ("music", "select ts as t from activity where source = 'spotify' and ts >= %(a)s and ts < %(b)s"),
            ("task", "select completed_at as t from tasks where gone_at is null and completed_at >= %(a)s and completed_at < %(b)s"),
            ("task", "select due_at as t from tasks where gone_at is null and status = 0 and not all_day "
                     "and due_at >= %(a)s and due_at < %(b)s")):
        for r in each(sql):
            grid.moment(kind, r["t"])
    chats = {(grid.bucket(r["ts"]), r["id"]): r["ts"] for r in each(
        "select c.id, m.ts from ai_messages m join ai_chats c on c.id = m.chat_id "
        "where c.gone_at is null and m.role = 'user' and m.ts >= %(a)s and m.ts < %(b)s")}
    for ts in chats.values():
        grid.moment("chat", ts)

    missing = []
    # the analytics dates are in its own zone: ask for a day more on each side, the grid trims
    wide = [first - dt.timedelta(days=1), last + dt.timedelta(days=1)]
    photos = gold("select timestamp_utc from silver_photos where local_date between ? and ? "
                  "and coalesce(visibility,'timeline') <> 'hidden'", wide)
    if photos is None:
        missing.append("photo")
    for r in photos or []:
        grid.moment("photo", r["timestamp_utc"])
    proton = gold("select timestamp_utc, message_id from silver_emails where local_date between ? and ? "
                  "and not is_spam and not is_trash", wide)
    if proton is None:
        missing.append("email")
    ids = set()
    for r in proton or []:
        ids.add(r["message_id"])
        grid.moment("email", r["timestamp_utc"])
    # the same message can be in Proton and in Gmail
    for r in each("select ts, message_id from emails where ts >= %(a)s and ts < %(b)s and not is_spam and not is_trash"):
        if r["message_id"] not in ids:
            ids.add(r["message_id"])
            grid.moment("email", r["ts"])

    return {"start": first.isoformat(), "end": last.isoformat(), "step_hours": grid.step, "lasting": list(LASTING),
            "missing": missing, "kinds": grid.result()}
