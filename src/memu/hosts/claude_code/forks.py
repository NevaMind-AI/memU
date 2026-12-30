"""Recognize committed conversation prefixes copied by Claude Code --fork-session."""

from __future__ import annotations

import json
import logging
from collections import deque
from collections.abc import Iterable, Iterator
from dataclasses import replace
from itertools import islice
from pathlib import Path

from memu.hosts.base import RecordKind, TranscriptRead, TranscriptReadError, TranscriptSource

logger = logging.getLogger(__name__)


def _messages(records: Iterable[str]) -> Iterator[tuple[int, dict]]:
    for index, record in enumerate(records):
        try:
            row = json.loads(record)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict) and row.get("type") in ("user", "assistant"):
            yield index, row


def _shared_prefix(records: list[str], committed: Iterable[str]) -> int:
    """Ignore metadata rows, which differ in number between parent and fork."""
    end = 0
    for (index, row), (_, other) in zip(_messages(records), _messages(committed), strict=False):
        uid = row.get("uuid")
        if not isinstance(uid, str) or not uid.strip() or not isinstance(row.get("message"), dict):
            break
        if any(row.get(k) != other.get(k) for k in ("uuid", "type", "message", "isMeta", "isCompactSummary")):
            break
        end = index + 1
    return end


def exclude_inherited(
    path: Path,
    read: TranscriptRead,
    manifest: dict[str, dict[str, object]],
    source: TranscriptSource,
) -> TranscriptRead:
    """Only already acknowledged rows in sibling sessions can establish a fork."""
    if not manifest or read.prior_records or not read.records or "subagents" in path.relative_to(source.root()).parts:
        return read
    first = next(_messages(read.records), None)
    if first is None or not first[1].get("uuid") or first[1].get("isSidechain"):
        return read
    end = 0
    for sibling in path.parent.glob("*.jsonl"):
        cursor = manifest.get(source.key(sibling))
        if sibling == path or not isinstance(cursor, dict):
            continue
        lines = cursor.get("lines")
        if not isinstance(lines, int) or lines <= 0:
            continue
        try:
            committed = islice(source._iter_jsonl_records(sibling), lines)
            end = max(end, _shared_prefix(read.records, committed))
        except TranscriptReadError as exc:
            logger.warning("Cannot verify inherited history against %s: %s", sibling, exc.cause)

    if not end:
        return read
    # Preserve the fork's own line numbering even when all its turns are inherited.
    prior = deque(
        (line for line in islice(read.records, end) if source.classify(line) is RecordKind.MESSAGE), maxlen=16
    )
    return replace(read, records=read.records[end:], offset=read.offset + end, prior_records=tuple(prior))
