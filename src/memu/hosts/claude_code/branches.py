"""Follow Claude Code resumes without changing physical transcript offsets."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import replace

from memu.hosts.base import RecordKind, TranscriptRead
from memu.hosts.claude_records import classify_claude_record


class BranchHistory:
    """Index reply IDs while streaming. A resume can target a reply older than the context ring."""

    def __init__(self) -> None:
        self._replies: dict[str, int] = {}
        self._jumps: dict[int, int] = {}
        self._last_user = -1

    def observe(self, records: Iterator[str]) -> Iterator[str]:
        for index, record in enumerate(records):
            if '"uuid"' in record or "compact_boundary" in record or "isCompactSummary" in record:
                self._observe(index, record)
            yield record

    def _observe(self, index: int, record: str) -> None:
        try:
            row = json.loads(record)
        except json.JSONDecodeError:
            return
        if not isinstance(row, dict) or row.get("isSidechain"):
            return
        if row.get("isCompactSummary") or row.get("subtype") == "compact_boundary":
            self._replies.clear()
            return
        uid = row.get("uuid")
        if not isinstance(uid, str) or not uid:
            return
        if row.get("type") == "assistant":
            self._replies[uid] = index
        elif row.get("type") == "user" and classify_claude_record(record) is RecordKind.MESSAGE:
            parent = row.get("parentUuid")
            anchor = self._replies.get(parent) if isinstance(parent, str) else None
            if anchor is not None and anchor < self._last_user:
                self._jumps[index] = anchor
            self._last_user = index

    def active_branch(self, read: TranscriptRead, prior_indices: list[int]) -> TranscriptRead:
        """Walk backwards so a later resume can also return to an earlier branch."""
        if not read.changed or not self._jumps:
            return read
        prior = list(zip(prior_indices, read.prior_records, strict=True))
        # A jump can itself belong to an abandoned branch. Only follow live ones.
        tip = read.total_lines
        for index, anchor in reversed(self._jumps.items()):
            if index >= tip:
                continue
            tip = anchor + 1
            # Keep physical line offsets intact for split-window cursors.
            for skipped in range(max(tip, read.offset), index):
                read.records[skipped - read.offset] = "{}"
            if tip < read.offset:
                prior = [(pos, row) for pos, row in prior if not tip <= pos < index]
                if not prior:
                    break
        return replace(read, prior_records=tuple(row for _, row in prior))
