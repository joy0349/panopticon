"""Writing the chunks of a resumable upload.

The same upload can have two writers at once: a retry after a dropped connection, while the old
request is still draining, or the same files chosen twice (the browser then resumes one upload from
both). Every chunk is therefore written at its own position in the file, never appended: both
writers send the same bytes, so overlapping writes change nothing.
"""
from __future__ import annotations

import pathlib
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
