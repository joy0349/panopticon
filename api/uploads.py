"""Writing the chunks of a resumable upload.

The same upload can have two writers at once: a retry after a dropped connection, while the old
request is still draining, or the same files chosen twice (the browser then resumes one upload from
both). Every chunk is therefore written at its own position in the file, never appended: both
writers send the same bytes, so overlapping writes change nothing.
"""
from __future__ import annotations

import pathlib
import time
from collections.abc import AsyncIterable


class TooLong(Exception):
    """More data than the upload said it would be."""


class Mismatch(Exception):
    """The request does not start where the file ends."""


class Gone(Exception):
    """No such upload (finished, cancelled or thrown away)."""


def offset(part: pathlib.Path, length: int) -> int:
    """How much has arrived. A file longer than announced cannot be trusted anywhere: drop it."""
    try:
        size = part.stat().st_size
    except FileNotFoundError:
        raise Gone() from None
    if size > length:
        part.unlink(missing_ok=True)
        raise Gone()
    return size


async def receive(part: pathlib.Path, length: int, start: int, chunks: AsyncIterable[bytes]) -> tuple[int, bool]:
    """Writes a request body at `start`. Returns (where it ended, whether another request had
    already finished the upload)."""
    if start != offset(part, length):
        raise Mismatch()
    try:
        fh = part.open("r+b")
    except FileNotFoundError:
        raise Gone() from None
    position = start
    with fh:
        fh.seek(start)
        async for chunk in chunks:
            if not part.exists():  # the other writer finished it and moved it away
                return length, True
            if position + len(chunk) > length:
                raise TooLong()
            fh.write(chunk)
            fh.flush()
            position += len(chunk)
    return position, not part.exists()


STALE_AFTER = 7 * 24 * 3600


def sweep(incoming: pathlib.Path, now: float | None = None, max_age: float = STALE_AFTER) -> int:
    """Removes uploads nobody has written to for `max_age` seconds (a half-sent file whose browser never came back),
    both the `.part` and its `.json`. Returns how many uploads were dropped."""
    now = time.time() if now is None else now
    dropped = 0
    for part in incoming.glob("*.part"):
        try:
            if now - part.stat().st_mtime < max_age:
                continue
            part.unlink(missing_ok=True)
            part.with_suffix(".json").unlink(missing_ok=True)
            dropped += 1
        except OSError:
            continue
    for orphan in incoming.glob("*.json"):  # metadata whose data file is already gone
        try:
            if not orphan.with_suffix(".part").exists() and now - orphan.stat().st_mtime >= max_age:
                orphan.unlink(missing_ok=True)
        except OSError:
            continue
    return dropped
