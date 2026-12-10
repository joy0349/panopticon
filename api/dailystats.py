"""The daily measures and the arithmetic on them, shared by importers/analyze.py (the Insights
feed) and api/stats.py (the Analytics page), so the two cannot disagree. Standard library only.
Installed into both /opt/panopticon/api and /opt/panopticon/importers."""
from __future__ import annotations

import bisect
import datetime as dt
import math
import statistics

# in the order every page lists them, related ones together
# key: (label, unit, family, counted (a day without records is 0), smallest difference worth saying)
METRICS = {
    # movement
    "steps": ("steps", "", "movement", False, 2500),
    "distance_km": ("distance", "km", "movement", False, 2),
    "floors": ("floors", "", "movement", False, 5),
    "active_min": ("active time", "min", "movement", False, 30),
    "exercise_min": ("exercise", "min", "movement", True, 30),
    "active_kcal": ("active calories", "kcal", "movement", False, 150),
    # sleep
    "sleep_h": ("sleep", "h", "sleep", False, 1.5),
    "sleep_score": ("sleep score", "", "sleep", False, 12),
    "sleep_deep_min": ("deep sleep", "min", "sleep", False, 30),
    "sleep_rem_min": ("REM sleep", "min", "sleep", False, 30),
    "sleep_light_min": ("light sleep", "min", "sleep", False, 60),
    "sleep_awake_min": ("awake time", "min", "sleep", False, 20),
    "energy_score": ("energy score", "", "energy", False, 12),
    # heart and body
    "resting_hr": ("resting heart rate", "bpm", "heart", False, 6),
    "avg_hr": ("avg heart rate", "bpm", "heart", False, 8),
    "max_hr": ("max heart rate", "bpm", "heart", False, 20),
    "blood_oxygen": ("blood oxygen", "%", "oxygen", False, 2),
    "blood_oxygen_low": ("min blood oxygen", "%", "oxygen", False, 4),
    "skin_temp": ("skin temp", "°C", "temperature", False, 0.8),
    "weight_kg": ("weight", "kg", "body", False, 1),
    "body_fat_pct": ("body fat", "%", "body", False, 3),
    # messages, calls and mail
    "texts_sent": ("texts sent", "", "texts", True, 25),
    "texts_received": ("texts received", "", "texts", True, 30),
    "calls_n": ("calls", "", "calls", True, 4),
    "call_min": ("call time", "min", "calls", True, 30),
    "mail_sent": ("emails sent", "", "mail sent", True, 5),
    "mail_received": ("emails received", "", "mail", True, 20),
    "discord_sent": ("Discord sent", "", "discord", True, 30),
    "github_commits": ("GitHub commits", "", "github", True, 10),
    "github_prs": ("GitHub pull requests opened", "", "github", True, 2),
    "github_prs_merged": ("GitHub pull requests merged", "", "github", True, 2),
    "github_issues": ("GitHub issues opened", "", "github", True, 2),
    "github_reviews": ("GitHub reviews", "", "github", True, 3),
    "github_comments": ("GitHub comments", "", "github", True, 5),
    "github_stars": ("GitHub stars given", "", "github", True, 3),
    "github_repos": ("GitHub repositories created", "", "github", True, 1),
    "hinge_likes": ("Hinge likes sent", "", "hinge", True, 5),
    "hinge_skips": ("Hinge passes", "", "hinge", True, 30),
    "hinge_blocks": ("Hinge blocks", "", "hinge", True, 3),
    "hinge_sent": ("Hinge messages sent", "", "hinge", True, 10),
    "hinge_received": ("Hinge messages received", "", "hinge", True, 10),
    "hinge_chats": ("Hinge new conversations", "", "hinge", True, 2),
    "hinge_like_rate": ("Hinge like rate (90 days)", "%", "hinge", False, 3),
    "hinge_chat_rate": ("Hinge conversations per like (90 days)", "%", "hinge", False, 5),
    # Instagram
    "instagram_sent": ("IG messages sent", "", "instagram", True, 30),
    "instagram_received": ("IG messages received", "", "instagram", True, 40),
    "reels_dm_sent": ("reels sent", "", "instagram", True, 10),
    "reels_dm_received": ("reels received", "", "instagram", True, 10),
    "reels_scrolled": ("reels scrolled", "", "reels", False, 200),
    "ig_likes": ("IG likes", "", "instagram activity", True, 50),
    "ig_story_likes": ("IG story likes", "", "instagram activity", True, 10),
    "ig_saves": ("IG saves", "", "instagram activity", True, 5),
    "ig_comments": ("IG comments", "", "instagram activity", True, 3),
    "ig_posts": ("IG posts", "", "instagram activity", True, 3),
    "ig_follows": ("IG follows", "", "instagram activity", True, 5),
    "ig_followers": ("IG new followers", "", "instagram activity", True, 5),
    # screen and media
    "screen_h": ("screen time", "h", "screen", False, 2),
    "unlocks": ("unlocks", "", "screen", False, 20),
    "notifications": ("notifications", "", "screen", False, 30),
    "web_visits": ("web visits", "", "browsing", True, 150),
    "searches": ("searches", "", "browsing", True, 20),
    "maps_lookups": ("Maps activity", "", "browsing", True, 20),
    "ai_prompts": ("AI prompts", "", "ai chats", True, 20),
    "gemini_prompts": ("Gemini activity", "", "ai chats", True, 20),
    "youtube": ("YouTube videos", "", "browsing", True, 20),
    "watch_h": ("watch time", "h", "watching", True, 2),
    "spotify_plays": ("Spotify plays", "", "music", True, 20),
    "photos": ("photos", "", "photos", True, 20),
    # money and tasks
    "spend": ("spending", "$", "spend", True, 100),
    "purchases": ("purchases", "", "spend", True, 4),
    "tasks_done": ("tasks done", "", "tasks", True, 5),
    # weather
    "temp_high": ("high temp", "°F", "weather", False, 12),
    "temp_low": ("low temp", "°F", "weather", False, 12),
    "rain_in": ("rain", "in", "weather", False, 0.5),
    "sun_h": ("sunshine", "h", "weather", False, 3),
}
# shown on the Analytics page (and to Ask) only: left out of the insights, digests and the week table
ANALYTICS_ONLY = frozenset((
    "floors", "active_kcal", "sleep_deep_min", "sleep_rem_min", "sleep_light_min", "sleep_awake_min", "avg_hr",
    "max_hr", "blood_oxygen_low", "weight_kg", "body_fat_pct", "instagram_received",
    "ig_likes", "ig_story_likes", "ig_saves", "ig_posts", "ig_comments", "ig_follows",
    "ig_followers", "calls_n", "maps_lookups", "gemini_prompts",
    "spotify_plays", "purchases", "temp_low",
    "github_commits", "github_prs", "github_prs_merged", "github_issues", "github_reviews", "github_comments",
    "github_stars", "github_repos",
    "hinge_likes", "hinge_skips", "hinge_blocks", "hinge_sent", "hinge_received", "hinge_chats",
    "hinge_like_rate", "hinge_chat_rate",
))

MIN_SHARED = 60     # days two measures must share before they are compared
ODD_SCORE = 3.5     # robust z-score from which a day is unusual
ODD_BASE = 90       # days before it that say what is usual
ODD_ENOUGH = 30     # of which this many must have a value


def ranks(values: list[float]) -> list[float]:
    order = sorted(values)
    return [(bisect.bisect_left(order, v) + bisect.bisect_right(order, v) + 1) / 2 for v in values]


def pearson(x: list[float], y: list[float]) -> float:
    mx, my = statistics.fmean(x), statistics.fmean(y)
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y))
    sxx, syy = sum((a - mx) ** 2 for a in x), sum((b - my) ** 2 for b in y)
    return sxy / math.sqrt(sxx * syy) if sxx > 0 and syy > 0 else 0.0


def detrended(days: dict) -> dict:
    """Each day against its own surroundings (median of +-14 days) and its weekday, so that two
    measures which merely both grew over the years, or both follow the week, do not look related."""
    ordered = sorted(days)
    out = {}
    for d in ordered:
        lo = bisect.bisect_left(ordered, d - dt.timedelta(days=14))
        hi = bisect.bisect_right(ordered, d + dt.timedelta(days=14))
        if hi - lo >= 10:
            out[d] = days[d] - statistics.median(days[k] for k in ordered[lo:hi])
    weekday: dict = {}
    for d, v in out.items():
        weekday.setdefault(d.weekday(), []).append(v)
    middle = {k: statistics.fmean(v) for k, v in weekday.items()}
    return {d: v - middle[d.weekday()] for d, v in out.items()}


def p_value(r: float, n: int) -> float:
    """Two-sided, for a rank correlation over n pairs (Fisher's z)."""
    if n <= 3:
        return 1.0
    z = math.atanh(max(-0.999999, min(0.999999, r))) * math.sqrt((n - 3) / 1.06)
    return math.erfc(abs(z) / math.sqrt(2))


def bh_adjust(ps: list[float]) -> list[float]:
    """Benjamini-Hochberg adjusted p-values, in the order given."""
    order = sorted(range(len(ps)), key=ps.__getitem__)
    out, best = [1.0] * len(ps), 1.0
    for rank in range(len(ps), 0, -1):
        i = order[rank - 1]
        best = min(best, ps[i] * len(ps) / rank)
        out[i] = best
    return out


def oddness(days: dict, day: dt.date, smallest: float):
    """(score, usual value) of one day against the ODD_BASE days before it, or None."""
    base = [days[d] for n in range(1, ODD_BASE + 1) if (d := day - dt.timedelta(days=n)) in days]
    if len(base) < ODD_ENOUGH:
        return None
    mid = statistics.median(base)
    spread = max(1.4826 * statistics.median(abs(x - mid) for x in base), smallest / 3)
    return abs(days[day] - mid) / spread, mid
