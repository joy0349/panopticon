#!/usr/bin/env python3
"""The weekly summary in words, written by the local model from the numbers analyze.py stored.
Only figures go into the prompt: no messages, names or places. Runs hourly, asks the model only
when the week's figures changed (and then at most every six hours)."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import sys

import analyze
import llm

SYSTEM = ("You write a short review for one person from figures about their own week or month. "
          "Use only the figures given; never invent numbers, causes, advice about health, or events. "
          "Each line already says whether it was more or less than usual: keep that direction exactly. "
          "Three to five flowing sentences, addressed as 'you', grouping related figures; do not recite them one by one. "
          "No headings or lists.")


def compared(value: float, usual: float | None) -> str:
    """The comparison in words: a small model gets the direction wrong if left to work it out."""
    if usual is None:
        return "no comparison"
    if not usual:
        return "usually none" if value else "about the same as usual"
    percent = round((value - usual) / usual * 100)
    if abs(percent) < 5:
        return "about the same as usual"
    return f"{abs(percent)}% {'MORE' if percent > 0 else 'LESS'} than usual"


def notable(items: list[dict], most: int = 6) -> list[dict]:
    """The biggest departures from usual: given every figure, the model recites them all."""
    # a tenth either way, and a difference that means something: 0 emails against 0.25 is not a collapse
    changed = [i for i in items if i["usual"] and abs(i["value"] - i["usual"]) / i["usual"] >= 0.1
               and abs(i["value"] - i["usual"]) >= analyze.METRICS[i["metric"]][4] / 5]
    return sorted(changed, key=lambda i: -abs(i["value"] - i["usual"]) / i["usual"])[:most]


def prompt(start: dt.date, items: list[dict], unusual: list[tuple], monthly: bool = False) -> str:
    if monthly:
        lines = [f"The month of {start:%B} {start.year}. Each line: measure, that month, usual for the three months before."]
    else:
        lines = [f"Week of {start:%B} {start.day}, {start.year} (Monday to Sunday). Each line: measure, that week, "
                 "usual for the four weeks before."]
    for i in notable(items, 8 if monthly else 6):
        kind = "total" if i["total"] else "daily average"
        usual = compared(i["value"], i["usual"])
        if i["usual"] is not None:
            usual += f" (usual {analyze.number(i['usual'], i['unit'])})"
        short = f", only {i['days']} days recorded" if i["days"] < (28 if monthly else 7) else ""
        lines.append(f"- {i['label']} ({kind}): {analyze.number(i['value'], i['unit'])}, {usual}{short}")
    if not notable(items):
        lines.append("- everything measured was within a tenth of usual")
    if unusual:
        lines.append("Single days that stood out in that week:")
        lines += [f"- {title}: {body}" for title, body in unusual]
    return "\n".join(lines)


def numbers(text: str) -> set[float]:
    return {float(n.replace(",", "")) for n in re.findall(r"\d+(?:,\d{3})*(?:\.\d+)?", text)}


def invented(story: str, figures: str) -> list[float]:
    """Numbers in the model's text that it was not given."""
    return sorted(numbers(story) - numbers(figures))


def fingerprint(text: str) -> str:
    return hashlib.sha256((SYSTEM + text).encode()).hexdigest()


def write(conn, monthly: bool) -> int:
    table, key = ("months", "month") if monthly else ("digests", "week")
    row = conn.execute(f"select {key}, items, narrative_of, narrative_at from {table} order by {key} desc limit 1").fetchone()
    if not row or not row[1]:
        return 0
    start, items, of, at = row
    unusual = [] if monthly else conn.execute(
        "select title, body from insights where kind = 'unusual' and day >= %s and day < %s order by day",
        (start, start + dt.timedelta(days=7))).fetchall()
    text = prompt(start, items, unusual, monthly)
    mark = fingerprint(text)
    if mark == of or (at and dt.datetime.now(dt.timezone.utc) - at < dt.timedelta(hours=6)):
        return 0
    story, wrong, asked = "", [], text
    try:
        for _ in range(3):
            story = llm.chat(SYSTEM, asked, 300)
            wrong = invented(story, text)
            if story and not wrong:
                break
            listed = ", ".join(f"{n:g}" for n in wrong)
            asked = f"{text}\nA previous draft used numbers that are not above ({listed}). Use only the numbers above."
    except llm.Unavailable as exc:
        print(exc)
        return 1
    # better no words than words with made-up figures; the table is there either way
    kept = story[:4000] if story and not wrong else None
    conn.execute(f"update {table} set narrative = %s, narrative_of = %s, narrative_at = now() where {key} = %s",
                 (kept, mark, start))
    print(json.dumps({key: str(start), "characters": len(kept or ""), "rejected": kept is None}))
    return 0


def main() -> int:
    import psycopg

    if not llm.configured():
        print("no model key: nothing to do")
        return 0
    with psycopg.connect(os.environ.get("PG_DSN", "dbname=panopticon"), autocommit=True) as conn:
        return write(conn, False) or write(conn, True)


if __name__ == "__main__":
    sys.exit(main())
