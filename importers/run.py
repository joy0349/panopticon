#!/usr/bin/env python3
"""Panopticon ingestion pass, run as `collector` by panopticon-router.service.

1. phone sweep: copy new, settled files from the Syncthing folder (bronze/phone, which is
   never modified) into the inbox;
2. router: file everything in the inbox (see router.py);
3. importers: load `filed` manifest rows of known kinds into the serving database.
Importers are idempotent, so re-running over the same export adds nothing.
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import sys
import time
import uuid
import zipfile

import psycopg

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "router"))
import discord  # noqa: E402
import amazon  # noqa: E402
import hinge  # noqa: E402
import linkedin  # noqa: E402
import meta  # noqa: E402
import parsers  # noqa: E402
import pst  # noqa: E402
import router  # noqa: E402
import spotify  # noqa: E402
import takeout  # noqa: E402

PHONE = router.ROOT / "phone"
INBOX = router.ROOT / "inbox"
SETTLE_S = 60
BATCH = 2000

POINT_SQL = (
    "insert into location_points (ts, geom, accuracy_m, altitude_m, speed_mps, source, device, manifest_id) "
    "values (%(ts)s, ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326)::geography, %(accuracy_m)s, "
    "%(altitude_m)s, %(speed_mps)s, %(source)s, %(account)s, %(manifest_id)s) on conflict do nothing"
)
VISIT_SQL = (
    "insert into visits (start_ts, end_ts, geom, place_id, label, source, manifest_id) values "
    "(%(start_ts)s, %(end_ts)s, case when %(lat)s::float8 is null then null else "
    "ST_SetSRID(ST_MakePoint(%(lon)s::float8, %(lat)s::float8), 4326)::geography end, "
    "%(place_id)s, %(label)s, 'google-timeline', %(manifest_id)s) on conflict do nothing"
)
HINGE_SQL = (
    "insert into hinge_events (ts, kind, account, dedupe, manifest_id) values "
    "(%(ts)s, %(kind)s, %(account)s, %(dedupe)s, %(manifest_id)s) on conflict do nothing"
)
MESSAGE_SQL = (
    "insert into messages (ts, channel, direction, address, contact, body, source, dedupe, manifest_id) values "
    "(%(ts)s, %(channel)s, %(direction)s, %(address)s, %(contact)s, %(body)s, %(source)s, %(dedupe)s, "
    "%(manifest_id)s) on conflict do nothing"
)
CALL_SQL = (
    "insert into calls (ts, direction, address, contact, duration_s, source, dedupe, manifest_id) values "
    "(%(ts)s, %(direction)s, %(address)s, %(contact)s, %(duration_s)s, %(source)s, %(dedupe)s, "
    "%(manifest_id)s) on conflict do nothing"
)
ACTIVITY_SQL = (
    "insert into activity (ts, source, account, product, title, url, detail, dedupe, manifest_id) values "
    "(%(ts)s, %(source)s, %(account)s, %(product)s, %(title)s, %(url)s, %(detail)s, %(dedupe)s, %(manifest_id)s) on conflict do nothing"
)
EVENT_SQL = (
    "insert into calendar_events (start_ts, end_ts, all_day, source, calendar, summary, location, description, "
    "rrule, account, dedupe, manifest_id) values (%(start_ts)s, %(end_ts)s, %(all_day)s, 'google', %(calendar)s, %(summary)s, "
    "%(location)s, %(description)s, %(rrule)s, %(account)s, %(dedupe)s, %(manifest_id)s) on conflict do nothing"
)
CONTACT_SQL = (
    "insert into contacts (source, name, emails, phones, org, birthday, account, dedupe, manifest_id) values "
    "(%(source)s, %(name)s, %(emails)s::text[], %(phones)s::text[], %(org)s, %(birthday)s, %(account)s, %(dedupe)s, "
    "%(manifest_id)s) on conflict do nothing"
)
EMAIL_SQL = (
    "insert into emails (ts, source, account, message_id, thread_id, direction, from_addr, from_name, to_addrs, cc_addrs, "
    "subject, body, labels, is_spam, is_trash, attachments, manifest_id) values (%(ts)s, %(source)s, %(account)s, %(message_id)s, "
    "%(thread_id)s, %(direction)s, %(from_addr)s, %(from_name)s, %(to_addrs)s::text[], %(cc_addrs)s::text[], "
    "%(subject)s, %(body)s, %(labels)s::text[], %(is_spam)s, %(is_trash)s, %(attachments)s, %(manifest_id)s) "
    "on conflict do nothing"
)
# a later export has the final numbers for a day an earlier one cut short
METRIC_SQL = (
    "insert into daily_metrics (date, source, account, metric, value, manifest_id) values "
    "(%(date)s, 'google-fit', %(account)s, %(metric)s, %(value)s, %(manifest_id)s) on conflict (source, account, metric, date) "
    "do update set value = excluded.value, manifest_id = excluded.manifest_id "
    "where daily_metrics.value is distinct from excluded.value"
)
HEALTH_SQL = (
    "insert into health_samples (source, type, uid, start_ts, end_ts, value, unit, device, data, manifest_id) values "
    "('google-fit', %(type)s, %(uid)s, %(start_ts)s, %(end_ts)s, %(value)s, %(unit)s, %(device)s, %(data)s::jsonb, "
    "%(manifest_id)s) on conflict (source, type, uid) do nothing"
)
PURCHASE_SQL = (
    "insert into purchases (ts, source, account, order_id, title, asin, qty, unit_price, total, currency, category, status, "
    "dedupe, manifest_id) values (%(ts)s, %(source)s, %(account)s, %(order_id)s, %(title)s, %(asin)s, %(qty)s, "
    "%(unit_price)s, %(total)s, %(currency)s, %(category)s, %(status)s, %(dedupe)s, %(manifest_id)s) on conflict do nothing"
)
CONNECTION_SQL = (
    "insert into connections (source, account, relation, username, name, url, since, dedupe, manifest_id) values "
    "(%(source)s, %(account)s, %(relation)s, %(username)s, %(name)s, %(url)s, %(since)s, %(dedupe)s, "
    "%(manifest_id)s) on conflict do nothing"
)
DISCORD_CHANNEL_SQL = (
    "insert into discord_channels (id, type, name, guild_id, guild_name, other_id, other_name, manifest_id) values "
    "(%(id)s, %(type)s, %(name)s, %(guild_id)s, %(guild_name)s, %(other_id)s, %(other_name)s, %(manifest_id)s) "
    "on conflict (id) do update set type = excluded.type, name = coalesce(excluded.name, discord_channels.name), "
    "guild_id = coalesce(excluded.guild_id, discord_channels.guild_id), "
    "guild_name = coalesce(excluded.guild_name, discord_channels.guild_name), "
    "other_id = coalesce(excluded.other_id, discord_channels.other_id), "
    "other_name = coalesce(excluded.other_name, discord_channels.other_name) "
    # a channel that is already there unchanged is not counted again
    "where (discord_channels.type, discord_channels.name, discord_channels.guild_id, discord_channels.guild_name, "
    "discord_channels.other_id, discord_channels.other_name) is distinct from "
    "(excluded.type, coalesce(excluded.name, discord_channels.name), coalesce(excluded.guild_id, discord_channels.guild_id), "
    "coalesce(excluded.guild_name, discord_channels.guild_name), coalesce(excluded.other_id, discord_channels.other_id), "
    "coalesce(excluded.other_name, discord_channels.other_name))"
)
SQL = {"hinge_event": HINGE_SQL, "discord_channel": DISCORD_CHANNEL_SQL, "connection": CONNECTION_SQL, "point": POINT_SQL, "visit": VISIT_SQL, "message": MESSAGE_SQL, "call": CALL_SQL,
       "activity": ACTIVITY_SQL, "event": EVENT_SQL, "contact": CONTACT_SQL, "email": EMAIL_SQL,
       "metric": METRIC_SQL, "health": HEALTH_SQL, "purchase": PURCHASE_SQL}
NOUNS = {"point": "location points", "visit": "visits", "message": "messages", "call": "calls",
         "activity": "activity entries", "event": "calendar events", "contact": "contacts",
         "email": "emails", "metric": "daily health values", "connection": "connections",
         "health": "health samples", "discord_channel": "Discord channels", "purchase": "purchases",
         "hinge_event": "Hinge events"}
DEFAULTS = {"accuracy_m": None, "altitude_m": None, "speed_mps": None}
# parsers that predate several sources per table leave `source` out
SOURCES = {"email": "gmail", "message": "sms-backup", "activity": "google", "contact": "google", "call": "sms-backup",
           "point": "google-timeline"}


def single(parse):
    """A kind that is one file: one unit of work."""
    def units(path, name):
        yield name, lambda: parse(path)
    return units


def streamed(handler):
    def parse(path):
        with open(path, "rb") as fh:
            yield from handler(fh, path)
    return single(parse)


def archive(path, name):
    """A Takeout archive: one unit per member we can read; the rest is counted, not read."""
    skipped: dict[str, int] = {}
    for member, opener in takeout.members(path):
        if opener is None:
            group = takeout.skip_group(member)
            skipped[group] = skipped.get(group, 0) + 1
            continue

        def parse(member=member, opener=opener):
            with opener() as fh:
                yield from takeout.handler_for(member)(fh, member)

        yield member, parse
    if skipped:
        top = sorted(skipped.items(), key=lambda kv: -kv[1])
        text = ", ".join(f"{k} ({v})" for k, v in top[:12]) + (", ..." if len(top) > 12 else "")
        yield None, "not imported: " + text


def earlier_display(username) -> str | None:
    """The account's display name from an export already imported: a short export may lack the
    profile, and without the name sent and received messages cannot be told apart."""
    if not username:
        return None
    with psycopg.connect(router.PG_DSN, autocommit=True) as conn:
        rows = conn.execute("select stored_path, original_name from manifest where kind='meta-instagram' and account=%s "
                            "and status='imported' order by id desc limit 10", (username,)).fetchall()
    for path, name in rows:
        try:
            with zipfile.ZipFile(path) as zf:
                found = meta.owner(zf, name)[1]
        except (OSError, zipfile.BadZipFile, ValueError):
            continue
        if found:
            return found
    return None


def instagram(path, name):
    """An Instagram export (JSON format): one unit per member we can read."""
    skipped: dict[str, int] = {}
    with zipfile.ZipFile(path) as zf:
        username, display = meta.owner(zf, name)
        display = display or earlier_display(username)
        names = [i.filename for i in zf.infolist() if not i.is_dir()]
        if any("/messages/" in n and n.endswith("message_1.html") for n in names):
            raise ValueError("this is an HTML export; request it again in JSON format")
        for member in names:
            handler = meta.handler_for(member)
            if handler is None:
                if member.endswith(".json"):
                    key = meta.group(member)
                    skipped[key] = skipped.get(key, 0) + 1
                continue

            def parse(member=member, handler=handler):
                with zf.open(member) as fh:
                    yield from handler(fh, display)

            yield member, parse
    if skipped:
        top = sorted(skipped.items(), key=lambda kv: -kv[1])
        text = ", ".join(f"{k} ({v})" for k, v in top[:10]) + (", ..." if len(top) > 10 else "")
        yield None, "not imported: media files, and " + text


def instagram_account(path, name) -> str | None:
    with zipfile.ZipFile(path) as zf:
        return meta.owner(zf, name)[0]


def spotify_export(path, name):
    with psycopg.connect(router.PG_DSN, autocommit=True) as conn:
        direct = conn.execute("select url, ts from activity where source='spotify' and manifest_id is null").fetchall()
    yield from spotify.export(path, name, spotify.Seen(direct))


def discord_export(path, name):
    """A Discord data package: one unit per file we read; the rest is counted in the closing remark."""
    yield from discord.export(path, name)


def discord_account(path, name) -> str | None:
    with zipfile.ZipFile(path) as zf:
        return discord.owner(zf)


def linkedin_account(path, name) -> str | None:
    with zipfile.ZipFile(path) as zf:
        return linkedin.owner(zf)


def pst_account(path, name) -> str | None:
    return pst.owner(path)


IMPORTERS = {
    "discord": discord_export,
    "hinge": lambda path, name: hinge.export(path, name),
    "linkedin": lambda path, name: linkedin.export(path, name),
    "amazon": lambda path, name: amazon.export(path, name),
    "meta-instagram": instagram,
    "spotify": spotify_export,
    "google-timeline": single(parsers.load_timeline),
    "sms-backup": single(parsers.sms_backup),
    "call-log": single(parsers.sms_backup),
    "google-takeout": archive,
    "mbox": streamed(takeout.mbox),
    "outlook-pst": lambda path, name: pst.export(path, name),
    "calendar": streamed(takeout.calendar),
    "contacts": streamed(takeout.contacts),
}


PAPERLESS = pathlib.Path(os.environ.get("PAPERLESS_DIR", "/srv/local/paperless"))


def to_paperless(path: str, name: str, home: pathlib.Path = None) -> str:
    """Hands a copy to Paperless's consume folder; bronze keeps the original. It is written
    elsewhere first and moved in whole, so Paperless never reads half a file."""
    home = home or PAPERLESS
    safe = "".join(c for c in name if c.isprintable() and c not in '/\\').lstrip(". ")[-150:] or "document.pdf"
    if not safe.lower().endswith(".pdf"):
        safe += ".pdf"
    target = home / "consume" / safe
    if target.exists():  # a different file of the same name still waiting
        target = target.with_name(f"{uuid.uuid4().hex[:8]} {safe}")
    part = home / "incoming" / (uuid.uuid4().hex + ".part")
    shutil.copyfile(path, part)
    os.chmod(part, 0o644)
    part.rename(target)
    return "sent to Paperless"


def unfinished_backup(path: pathlib.Path, size: int) -> bool:
    """An SMS Backup & Restore file the phone is still writing: Syncthing can deliver it before
    its root element is closed. Other files are never held back."""
    name = path.name.lower()
    if not (name.endswith(".xml") and name.startswith(("sms-", "calls-"))):
        return False
    with open(path, "rb") as fh:
        fh.seek(max(size - 256, 0))
        tail = fh.read().rstrip()
    return not tail.endswith(b"</smses>" if name.startswith("sms-") else b"</calls>")


def phone_sweep(conn) -> int:
    if not PHONE.is_dir():
        return 0
    errors = 0
    for path in sorted(PHONE.rglob("*")):
        rel = path.relative_to(PHONE)
        # Syncthing's own folders and temporary files
        if any(p.startswith(".") or p.startswith("~syncthing~") for p in rel.parts):
            continue
        try:
            if not path.is_file() or path.is_symlink():
                continue
            st = path.stat()
            if time.time() - st.st_mtime < SETTLE_S or st.st_size == 0:
                continue
            key = (str(rel), st.st_size, st.st_mtime)
            if conn.execute("select 1 from phone_files where path=%s and size=%s and mtime=%s", key).fetchone():
                continue
            if unfinished_backup(path, st.st_size):  # not recorded, so the next sweep looks again
                print(f"phone sweep: waiting, unfinished backup {rel} ({st.st_size:,} bytes)")
                continue
            name =f"{uuid.uuid4().hex}__{path.name[:180]}"
            tmp = INBOX / "incoming" / (name + ".part")
            shutil.copyfile(path, tmp)
            os.chmod(tmp, 0o440)
            side = INBOX / "complete" / (name + ".upload.json")
            side.write_text(json.dumps({"filename": path.name[:180], "uploaded_by": "phone-sync"}))
            tmp.rename(INBOX / "complete" / name)
            conn.execute("insert into phone_files (path, size, mtime) values (%s,%s,%s)", key)
        except OSError as exc:
            errors += 1
            print(f"phone sweep error {rel}: {exc}", file=sys.stderr)
    return errors


def load(conn, manifest_id: int, account: str, rows, counts: dict, notes: dict) -> None:
    """Insert one unit's rows in one transaction; counts only what committed."""
    buffers: dict[str, list] = {k: [] for k in SQL}
    new: dict[str, int] = {}
    skipped: dict[str, int] = {}

    def flush(k):
        if buffers[k]:
            with conn.cursor() as cur:
                cur.executemany(SQL[k], buffers[k])
                new[k] = new.get(k, 0) + max(cur.rowcount, 0)
            buffers[k].clear()

    with conn.transaction():
        for k, row in rows:
            if k == "skipped":
                skipped[row["what"]] = skipped.get(row["what"], 0) + row["count"]
                continue
            if k == "chat":  # whether a message is mine depends on whose export this is
                k, row = "message", takeout.chat_message(row, account)
            buffers[k].append({**DEFAULTS, "source": SOURCES.get(k), **row, "manifest_id": manifest_id,
                               "account": account})
            if len(buffers[k]) >= BATCH:
                flush(k)
        for k in buffers:
            flush(k)
    for source, target in ((new, counts), (skipped, notes)):
        for k, v in source.items():
            target[k] = target.get(k, 0) + v


def summary(counts: dict) -> str:
    return ", ".join(f"{v:,} new {NOUNS[k]}" for k, v in counts.items() if v) or "nothing new"


def import_one(conn, manifest_id: int, kind: str, path: str, name: str, account: str | None) -> int:
    counts: dict[str, int] = {}
    notes: dict[str, int] = {}
    failures: list[str] = []
    extra = ""
    done = 0

    def record(status, detail):
        conn.execute("update manifest set status=%s, detail=%s where id=%s", (status, detail[:1500], manifest_id))

    if kind == "document":
        try:
            detail, failed = to_paperless(path, name), False
        except OSError as exc:
            detail, failed = f"could not hand to Paperless: {type(exc).__name__}", True
        record("error" if failed else "imported", detail)
        print(f"{'error' if failed else 'imported':12} {kind:16} {name}: {detail}")
        return int(failed)

    try:
        for label, parse in IMPORTERS[kind](path, name):
            if label is None:  # closing remark from the archive walker
                extra = parse
                continue
            try:
                load(conn, manifest_id, account or "", parse(), counts, notes)
            except psycopg.OperationalError:
                raise
            except Exception as exc:  # one bad member must not lose the others
                reason = " ".join(str(exc).split())
                failures.append(f"{label.rsplit('/', 1)[-1]}: {type(exc).__name__}: {reason}"[:250])
                print(f"import error {name}: {label}: {exc}", file=sys.stderr)
            done += 1
            if kind in ("google-takeout", "meta-instagram", "spotify", "discord", "outlook-pst"):
                record("filed", f"importing, {done} files read: {summary(counts)}")
    except psycopg.OperationalError:
        raise  # database trouble: leave the row filed and try again on the next run
    except Exception as exc:  # recorded on the row; bronze keeps the file for a fixed parser
        failures.append(f"{type(exc).__name__}: {exc}"[:300])
    parts = [summary(counts)]
    if failures:
        parts.insert(0, f"{len(failures)} failed: " + "; ".join(failures[:3]))
    parts += [f"skipped {v:,} {k}" for k, v in notes.items()]
    if extra:
        parts.append(extra)
    detail = ". ".join(parts)
    status = "error" if failures else "imported"
    record(status, detail)
    print(f"{status:12} {kind:16} {name}: {detail}")
    return 1 if failures else 0


WAITING = "waiting: which Google account is this from? Set it on the Inbox page"


def resolve_accounts(conn) -> None:
    """Every Takeout archive needs to know its account before it is imported, so that two
    accounts never overwrite each other. Order: chosen at upload, taken from another part
    of the same export, read from the archive itself; otherwise it waits to be told."""
    held = conn.execute(
        "select id, stored_path, original_name, detail from manifest where kind='google-takeout' "
        "and status='filed' and account is null order by id").fetchall()
    for manifest_id, path, name, detail in held:
        if detail == WAITING:
            continue
        try:
            account = takeout.detect_account(path)
        except Exception as exc:  # unreadable archive: it will be reported when assigned
            print(f"account detection failed for {name}: {exc}", file=sys.stderr)
            account = None
        if account:
            conn.execute("update manifest set account=%s where id=%s and account is null", (account, manifest_id))
    # parts of one export share their account (only when the known parts agree)
    known: dict[str, set] = {}
    for name, account in conn.execute(
            "select original_name, account from manifest where kind='google-takeout' and account is not null"):
        if takeout.export_id(name):
            known.setdefault(takeout.export_id(name), set()).add(account)
    for manifest_id, name in conn.execute(
            "select id, original_name from manifest where kind='google-takeout' and status='filed' "
            "and account is null").fetchall():
        accounts = known.get(takeout.export_id(name) or "", set())
        if len(accounts) == 1:
            conn.execute("update manifest set account=%s, detail=null where id=%s", (next(iter(accounts)), manifest_id))
        else:
            conn.execute("update manifest set detail=%s where id=%s", (WAITING, manifest_id))
            print(f"waiting      google-takeout   {name}: account unknown")


def main() -> int:
    errors = 0
    attempted: set[int] = set()
    while True:  # an import can run for hours: pick up whatever arrived meanwhile
        with psycopg.connect(router.PG_DSN, autocommit=True) as conn:
            errors += phone_sweep(conn)
        errors += router.main()
        with psycopg.connect(router.PG_DSN, autocommit=True) as conn:
            resolve_accounts(conn)
            row = conn.execute(
                "select id, kind, stored_path, original_name, account from manifest where status='filed' "
                "and kind = any(%s) and not (kind = 'google-takeout' and account is null) "
                "and not id = any(%s::bigint[]) order by id limit 1",
                (list(IMPORTERS) + (["document"] if (PAPERLESS / "consume").is_dir() else []), list(attempted)),
            ).fetchone()
            if not row:
                break
            attempted.add(row[0])
            if row[1] == "meta-instagram":
                # the export says whose it is; that beats whatever was left in the upload box
                try:
                    found = instagram_account(row[2], row[3])
                except Exception as exc:  # import_one will record what is wrong with the file
                    print(f"account detection failed for {row[3]}: {exc}", file=sys.stderr)
                    found = None
                if found:
                    row = (*row[:4], found)
                    conn.execute("update manifest set account=%s where id=%s", (found, row[0]))
            if row[1] in ("discord", "linkedin", "outlook-pst"):
                detect = {"discord": discord_account, "linkedin": linkedin_account, "outlook-pst": pst_account}[row[1]]
                try:
                    found = detect(row[2], row[3])
                except Exception as exc:  # import_one will record what is wrong with the file
                    print(f"account detection failed for {row[3]}: {exc}", file=sys.stderr)
                    found = None
                if found:
                    row = (*row[:4], found)
                    conn.execute("update manifest set account=%s where id=%s", (found, row[0]))
            errors += import_one(conn, *row)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
