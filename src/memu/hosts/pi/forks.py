"""Recognize the committed path copied by Pi /fork."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Iterator
from itertools import islice
from pathlib import Path

from memu.hosts.base import TranscriptRead, TranscriptReadError, TranscriptSource

logger = logging.getLogger(__name__)


def _entry(record: str) -> dict:
    try:
        row = json.loads(record)
    except json.JSONDecodeError:
        return {}
    return row if isinstance(row, dict) else {}


def _messages(records: Iterable[str]) -> Iterator[tuple[int, dict]]:
    for index, record in enumerate(records):
        row = _entry(record)
        if row.get("type") == "message":
            yield index, row


def _copied_prefix(records: list[str], committed: Iterable[str]) -> int:
    """A fork copies a path, so unrelated parent branches may occur between matches."""
    parent = _messages(committed)
    end = 0
    for index, row in _messages(records):
        uid = row.get("id")
        if not isinstance(uid, str) or not uid or not isinstance(row.get("message"), dict):
            break
        match = next((other for _, other in parent if other.get("id") == uid), None)
        if match is None or match.get("message") != row["message"]:
            break
        end = index + 1
    return end


def exclude_inherited(
    source: TranscriptSource, path: Path, read: TranscriptRead, manifest: dict[str, dict[str, object]]
) -> TranscriptRead:
    if read.start or not read.records:
        return read
    header = _entry(read.records[0])
    raw = header.get("parentSession")
    if header.get("type") != "session" or not isinstance(raw, str) or not raw:
        return read
    # Only consult a known session in this project. Never follow arbitrary
    # paths from a transcript, or trust a parent without a promoted cursor.
    reference = Path(raw)
    if reference.suffix != ".jsonl" or reference.parent != path.absolute().parent or "\x00" in raw:
        return read
    parent = path.with_name(reference.name)
    if parent == path or parent.is_symlink():
        return read
    cursor = manifest.get(source.key(parent))
    lines = cursor.get("lines") if isinstance(cursor, dict) else None
    if not isinstance(lines, int) or lines <= 0:
        return read
    try:
        end = _copied_prefix(read.records, islice(source._iter_jsonl_records(parent), lines))
    except TranscriptReadError as exc:
        logger.warning("Cannot verify Pi fork parent %s: %s", parent, exc.cause)
        return read
    # Keep the child's line offsets even for an entirely inherited session.
    for index in range(1, end):
        read.records[index] = "{}"
    return read
