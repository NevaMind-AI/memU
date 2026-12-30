"""pi v3 session transcripts: ``~/.pi/agent/sessions/<encoded-cwd>/*.jsonl``."""

from __future__ import annotations

import json
from collections.abc import Iterator
from itertools import islice
from pathlib import Path
from typing import ClassVar

from memu.hosts.base import RecordKind, TranscriptSource, TranscriptTrack
from memu.hosts.bridging.dehydrate import project_message_envelope

AGENT_DIR = "~/.pi/agent"
SESSION_DIR = "~/.pi/agent/sessions"

# Delete-only: unknown record, message, and content-block fields are preserved.
_RECORD_PRIVATE_FIELDS = frozenset({"id", "parentId", "timestamp"})
_MESSAGE_PRIVATE_FIELDS = frozenset({
    "api",
    "errorMessage",
    "model",
    "provider",
    "rawStopReason",
    "responseId",
    "stopReason",
    "timestamp",
    "usage",
})
_TOOL_RESULT_PRIVATE_FIELDS = frozenset({"details"})
_BLOCK_PRIVATE_FIELDS = frozenset({"thinkingSignature"})


def _drop_known_fields(value: dict[object, object], fields: frozenset[str]) -> bool:
    changed = False
    for field in fields:
        if field in value:
            del value[field]
            changed = True
    return changed


def _tree_links(records: Iterator[str]) -> list[int] | None:
    """Index parent positions without retaining old message bodies. Require an intact Pi tree."""
    positions: dict[str, int] = {}
    parents: list[int] = []
    root = -1
    for index, record in enumerate(records):
        try:
            entry = json.loads(record)
        except json.JSONDecodeError:
            return None
        if not isinstance(entry, dict):
            return None
        if index == 0 and entry.get("type") == "session":
            root = index
            parents.append(-1)
            continue
        uid = entry.get("id")
        if not isinstance(uid, str) or not uid or uid in positions or "parentId" not in entry:
            return None
        parent = entry["parentId"]
        if parent is not None and (not isinstance(parent, str) or parent not in positions):
            return None
        positions[uid] = index
        parents.append(root if parent is None else positions[parent])
    return parents


class PiTranscriptSource(TranscriptSource):
    """Split pi's parent-linked message entries into conversation and tool tracks."""

    name: ClassVar[str] = "pi"

    def __init__(self, session_dir: str | Path = SESSION_DIR) -> None:
        self._root = Path(session_dir).expanduser()

    def root(self) -> Path:
        return self._root

    def _iter_jsonl_records(self, path: Path) -> Iterator[str]:
        # /tree appends to the selected ancestor. Work backwards from the last
        # persisted entry before sanitization removes id and parentId.
        parents = _tree_links(super()._iter_jsonl_records(path))
        records = super()._iter_jsonl_records(path)
        if parents is None:
            yield from records
            return

        # Leave the header and physical cursor positions intact. Only consume
        # the indexed snapshot, deferring concurrent appends until the next run.
        skipped: set[int] = set()
        tip = len(parents) - 1
        while tip >= 0:
            parent = parents[tip]
            if parent + 1 < tip:
                skipped.update(range(parent + 1, tip))
            tip = parent
        for index, record in enumerate(islice(records, len(parents))):
            yield "{}" if index in skipped else record

    def session_id(self, path: Path) -> str:
        """Return the UUID Pi exports, without its filename timestamp prefix."""
        return path.stem.rsplit("_", 1)[-1]

    def sanitize(self, path: Path, record: str) -> str:
        """Remove known Pi runtime metadata from prepared transcript output."""
        del path  # Required by the host seam; every Pi session has the same record shape.
        try:
            entry = json.loads(record)
        except json.JSONDecodeError:
            return record
        if not isinstance(entry, dict):
            return record

        changed = _drop_known_fields(entry, _RECORD_PRIVATE_FIELDS)
        message = entry.get("message")
        if not isinstance(message, dict):
            return json.dumps(entry, ensure_ascii=False) if changed else record

        changed |= _drop_known_fields(message, _MESSAGE_PRIVATE_FIELDS)
        if message.get("role") == "toolResult":
            changed |= _drop_known_fields(message, _TOOL_RESULT_PRIVATE_FIELDS)

        content = message.get("content")
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict):
                    changed |= _drop_known_fields(block, _BLOCK_PRIVATE_FIELDS)

        return json.dumps(entry, ensure_ascii=False) if changed else record

    def project_track(self, clean: str, track: TranscriptTrack) -> str | None:
        return project_message_envelope(clean, track)

    def compaction_summary(self, record: str) -> str | None:
        try:
            entry = json.loads(record)
        except json.JSONDecodeError:
            return None
        if not isinstance(entry, dict) or entry.get("type") != "compaction":
            return None
        summary = entry.get("summary")
        return summary if isinstance(summary, str) else ""

    def classify(self, record: str) -> RecordKind:
        try:
            entry = json.loads(record)
        except json.JSONDecodeError:
            return RecordKind.OTHER
        if not isinstance(entry, dict) or entry.get("type") != "message":
            return RecordKind.OTHER

        message = entry.get("message")
        if not isinstance(message, dict):
            return RecordKind.OTHER
        role = message.get("role")
        if role in ("toolResult", "bashExecution"):
            return RecordKind.TOOL
        if role not in ("user", "assistant"):
            return RecordKind.OTHER

        content = message.get("content")
        if isinstance(content, str):
            return RecordKind.MESSAGE
        if not isinstance(content, list):
            return RecordKind.OTHER
        block_types = {
            block["type"] for block in content if isinstance(block, dict) and isinstance(block.get("type"), str)
        }
        if "text" in block_types:
            return RecordKind.MESSAGE
        if "toolCall" in block_types:
            return RecordKind.TOOL
        return RecordKind.OTHER
