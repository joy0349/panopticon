"""Amazon order history: the "Request My Data" archive (a ZIP, `Retail.OrderHistory.*.csv`) or the older
"Order History Report" CSV. Pure code, unit-testable.

One row per item bought -> `purchases` (source amazon). Matching an order to a bank transaction is done later,
from `order_id` and the day. Left out on purpose and named in the import note: everything else in the archive
(addresses, payment cards, search and browsing history, returns, digital content, Alexa). Cards and addresses
are never read, even when a file that holds them is in the archive.
Money columns differ between the two formats; an amount that does not parse stays empty instead of becoming 0.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import re
import zipfile
from collections.abc import Iterator
from decimal import Decimal, InvalidOperation

import parsers
import takeout

UTC = dt.timezone.utc
NOT_IMPORTED = "everything except order history (addresses, cards, browsing, returns, digital content stay in the archive)"
# header names per field, lowercased; first match wins. Both archive formats are covered.
FIELDS = {
    "order_id": ("order id",),
    "ordered": ("order date",),
    "title": ("product name", "title"),
    "asin": ("asin", "asin/isbn"),
    "qty": ("quantity",),
    "unit": ("unit price", "purchase price per unit"),
    "total": ("total owed", "item total", "shipment item subtotal"),
    "status": ("order status",),
    "currency": ("currency",),
    "category": ("category",),
}


def is_order_header(names) -> bool:
    low = {(n or "").strip().lower() for n in names}
    return "order id" in low and bool(low & {"product name", "title"}) and bool(low & {"order date"})


def money(value) -> Decimal | None:
    v = re.sub(r"[^\d.\-]", "", (value or "").replace(",", ""))
    if v in ("", "-", ".", "-."):
        return None
    try:
        got = Decimal(v)
    except InvalidOperation:
        return None
    return got if abs(got) < 1_000_000 else None


def when(value) -> dt.datetime | None:
    v = (value or "").strip()
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%m/%d/%y", "%m/%d/%Y"):
        try:
            t = dt.datetime.strptime(v, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
        return t if takeout.plausible(t) else None
    return None


def pick(row: dict, field: str) -> str:
    return next(((row.get(n) or "").strip() for n in FIELDS[field] if (row.get(n) or "").strip()), "")


def read_rows(raw: bytes) -> Iterator[dict]:
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig", "replace")))
    for row in reader:
        yield {(k or "").strip().lower(): (v or "") for k, v in row.items() if k}


def purchase_rows(rows) -> Iterator[tuple[str, dict]]:
    for r in rows:
        order, ts, title = pick(r, "order_id"), when(pick(r, "ordered")), takeout.clean(pick(r, "title"), 500)
        if not order or ts is None or not title:
            continue
        try:
            qty = max(1, int(float(pick(r, "qty") or 1)))
        except ValueError:
            qty = 1
        unit, total = money(pick(r, "unit")), money(pick(r, "total"))
        if total is None and unit is not None:
            total = unit * qty
        asin = pick(r, "asin").upper() or None
        status = pick(r, "status") or None
        yield "purchase", {"source": "amazon", "order_id": order, "ts": ts, "title": title, "asin": asin, "qty": qty,
                           "unit_price": unit, "total": total, "currency": (pick(r, "currency") or "USD")[:3].upper(),
                           "category": takeout.clean(pick(r, "category"), 120) or None, "status": status,
                           # the same item twice on one order (two shipments) keeps one row per shipment line
                           "dedupe": parsers.dedupe_key("amazon", order, asin or title, qty, total, status)}


def order_members(zf: zipfile.ZipFile) -> list[str]:
    out = []
    for i in zf.infolist():
        base = i.filename.rsplit("/", 1)[-1].lower()
        if i.is_dir() or not base.endswith(".csv"):
            continue
        if "orderhistory" in i.filename.lower().replace(" ", "").replace(".", "").replace("_", "") or base == "order history.csv":
            out.append(i.filename)
    return out


def export(path, name) -> Iterator[tuple[str | None, object]]:
    """(label, parse) per unit of work, then (None, closing remark). Same contract as the other importers."""
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as zf:
            members = order_members(zf)
            if not members:
                raise ValueError("this does not look like an Amazon data archive (no order history file)")
            for member in members:
                rows = list(read_rows(parsers.read_member(zf, member)))
                if rows and not is_order_header(rows[0]):
                    continue  # e.g. a refund or cancellation sheet with other columns
                yield member.rsplit("/", 1)[-1], (lambda rows=rows: purchase_rows(rows))
    else:
        with open(path, "rb") as fh:
            rows = list(read_rows(fh.read()))
        if not rows or not is_order_header(rows[0]):
            raise ValueError("this does not look like an Amazon order history report")
        yield name, lambda: purchase_rows(rows)
    yield None, f"not imported: {NOT_IMPORTED}"
