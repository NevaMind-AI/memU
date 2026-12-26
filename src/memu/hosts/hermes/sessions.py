"""Hermes Agent's session log: the SQLite store under the active Hermes home.

The whole of what makes this host Hermes. Everything the bridging task does with
these records is host-agnostic and lives in :mod:`memu.hosts.bridging`.

Hermes is the one supported host whose log is *only* ever SQLite, never
JSONL-on-disk (OpenClaw reads both): sessions and
their full message history live in two tables (``sessions``, ``messages``) of a
WAL-mode SQLite database under the Hermes home (``~/.hermes`` on POSIX,
``%LOCALAPPDATA%\\hermes`` on Windows; ``HERMES_HOME`` overrides either default,
in which case pass ``--session-dir`` pointing at that ``state.db``).
``<Hermes home>/sessions/saved/`` holds only manual snapshots and
is ignored. This is exactly the "different container" seam
:class:`~memu.hosts.base.TranscriptSource` anticipates: :meth:`discover`,
:meth:`read_records`, :meth:`key`, and :meth:`timestamp` are overridden; each
session row plays the role a session *file* plays elsewhere, and each message row
is serialized to one JSON record so :meth:`classify` still sees one record at a
time.

Hermes can reinsert protected messages when compacting a session in place.
Keep one record per database row so these copies never shift the line cursor.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any, ClassVar

from memu.hosts.base import RecordKind, TranscriptSource, TranscriptTrack
from memu.hosts.bridging.dehydrate import project_hermes_record

# Historical plugin deliveries remain excluded when mining existing sessions.
DELIVERY_PATTERN = re.compile(
    r"<!-- memu-hermes-retrieval:([0-9a-f]{32}) -->\n.*?\n<!-- /memu-hermes-retrieval:\1 -->", re.DOTALL
)

STATE_DB = "~/.hermes/state.db"


def hermes_home() -> Path:
    """Resolve the Hermes home within memu-cli.

    Mirrors Hermes's environment-based profile resolution: HERMES_HOME takes
    precedence over the platform default and its HERMES_DATA_DIR_SUFFIX.
    Hermes passes its active profile to subprocesses through HERMES_HOME.
    """
    if value := os.environ.get("HERMES_HOME", "").strip():
        return Path(os.path.expandvars(value)).expanduser()
    suffix = os.environ.get("HERMES_DATA_DIR_SUFFIX", "")
    if sys.platform == "win32":
        local_appdata = os.environ.get("LOCALAPPDATA", "").strip()
        root = Path(local_appdata) if local_appdata else Path.home() / "AppData" / "Local"
        return root / ("hermes" + suffix)
    return Path.home() / (".hermes" + suffix)


def state_db_path() -> Path:
    """Resolve the active Hermes session store."""
    return hermes_home() / "state.db"


_MESSAGE_ROLES = ("user", "assistant")

_ROW_COLUMNS = ("role", "content", "tool_call_id", "tool_calls", "tool_name", "timestamp")


_SUMMARY_START = "[CONTEXT COMPACTION — REFERENCE ONLY]"
_SUMMARY_END = "--- END OF CONTEXT SUMMARY — respond to the message below, not the summary above ---"
_PRIOR_START = "[PRIOR CONTEXT — for reference only; not a new message]\n"
_PRIOR_END = "\n\n[END OF PRIOR CONTEXT — COMPACTION SUMMARY BELOW]\n\n"


def _without_handoff(content: str) -> str | None:
    """Return the real text attached to a Hermes handoff, or None for ordinary messages."""
    prior = ""
    if content.startswith(_PRIOR_START):
        prior, _, content = content.removeprefix(_PRIOR_START).partition(_PRIOR_END)
    if not content.startswith(_SUMMARY_START):
        return None
    _, end, following = content.partition(_SUMMARY_END)
    if not end:
        return None
    return "\n\n".join(part for part in (prior, following.strip()) if part)


def _payload(row: tuple[Any, ...]) -> tuple[Any, ...]:
    # Resuming a session strips outer whitespace from stored text.
    _, role, content, *tools, _ = row
    return role, content.strip() if isinstance(content, str) else content, *tools


def _same_batch(left: tuple[Any, ...], right: tuple[Any, ...]) -> bool:
    # Hermes _insert_message_rows advances its fallback timestamp by one
    # microsecond for each live message that has no saved timestamp.
    stamp = left[-1]
    return isinstance(stamp, (float, int)) and right[-1] in (stamp, stamp + 1e-6)


def _restamped_copies(rows: list[tuple[Any, ...]], summary: int) -> set[int]:
    """Verify the protected prefix and suffix on either side of the handoff."""
    start = end = summary
    while start and _same_batch(rows[start - 1], rows[start]):
        start -= 1
    while end + 1 < len(rows) and _same_batch(rows[end], rows[end + 1]):
        end += 1

    copies: set[int] = set()
    for original, copied in enumerate(range(start, summary)):
        if original >= start or not rows[original][0] or _payload(rows[original]) != _payload(rows[copied]):
            break
        copies.add(copied)

    # The same insert can contain an unsaved new request. Match a complete
    # archived suffix, never a lone repeated phrase or the entire batch by time.
    tail = summary + 1
    for length in range(min(start, end - summary), 1, -1):
        if all(
            rows[start - length + i][0] and _payload(rows[start - length + i]) == _payload(rows[tail + i])
            for i in range(length)
        ):
            copies.update(range(tail, tail + length))
            break
    return copies


def _session_records(rows: list[tuple[Any, ...]]) -> list[str]:
    """Preserve originals and physical offsets even on a first scan after compaction."""
    archived: set[tuple[Any, ...]] = set()
    copies: set[int] = set()
    records: list[str] = []
    for index, row in enumerate(rows):
        compacted, role, content, *_, stamp = row
        if archived and role in _MESSAGE_ROLES and isinstance(content, str):
            remaining = _without_handoff(content)
            if remaining is not None:
                copies.update(_restamped_copies(rows, index))
                if not remaining:
                    copies.add(index)
                row = (compacted, role, remaining, *row[3:])

        message = (stamp, *_payload(row))
        if stamp is not None and message in archived:
            copies.add(index)
        if compacted:
            archived.add(message)
        record = {key: value for key, value in zip(_ROW_COLUMNS, row[1:], strict=True) if value is not None}
        records.append(json.dumps(record, ensure_ascii=False))
    for index in copies:
        records[index] = "{}"
    return records


class HermesTranscriptSource(TranscriptSource):
    """Hermes stores OpenAI-shaped chat rows: ``role`` + ``content`` + tool columns.

    A row is a conversation turn when its role is user or assistant and it says
    something (non-empty ``content``); an assistant row that only carries
    ``tool_calls``, and every ``tool`` row (the call's output, keyed by
    ``tool_call_id``), is a tool record. System rows and anything else are noise
    the mining jobs should never see.
    """

    name: ClassVar[str] = "hermes"

    def __init__(self, state_db: str | Path | None = None) -> None:
        self._db = Path(os.path.expanduser(str(state_db))) if state_db is not None else state_db_path()

    def root(self) -> Path:
        return self._db.parent

    def exists(self) -> bool:
        return self._db.is_file()

    def key(self, path: Path) -> str:
        """Sessions have no path of their own — the cursor key is the session id."""
        return path.name

    def session_id(self, path: Path) -> str:
        """The virtual path's full name is Hermes's session id."""
        return path.name

    def _connect(self) -> sqlite3.Connection:
        # Read-only: the bridging task must never take Hermes's write lock —
        # the gateway and live CLI sessions share this database in WAL mode.
        # The path is percent-encoded into a proper file: URI — pasted in raw,
        # a '%' in the path would decode and a '#' would truncate it, silently
        # taking ?mode=ro (and the read-only guarantee) with it.
        return sqlite3.connect(f"{self._db.resolve().as_uri()}?mode=ro", uri=True)

    def discover(self) -> list[Path]:
        """Sessions with messages, most-recently-active first, as virtual paths.

        The paths never touch the filesystem — the pipeline only hands them back
        to :meth:`key` and :meth:`read_records`.
        """
        if not self.exists():
            return []
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT session_id FROM messages GROUP BY session_id ORDER BY MAX(timestamp) DESC"
            ).fetchall()
        return [self.root() / session_id for (session_id,) in rows]

    def read_records(self, path: Path) -> list[str]:
        """One session's message rows, in insertion order, as JSON lines."""
        with self._connect() as conn:
            columns = {info[1] for info in conn.execute("PRAGMA table_info(messages)")}
            compacted = "compacted" if "compacted" in columns else "0"
            rows = conn.execute(
                f"SELECT {compacted}, {', '.join(_ROW_COLUMNS)} FROM messages WHERE session_id = ? ORDER BY id",  # noqa: S608
                (path.name,),
            ).fetchall()
        return _session_records(rows)

    def classify(self, record: str) -> RecordKind:
        try:
            row = json.loads(record)
        except json.JSONDecodeError:
            return RecordKind.OTHER
        if not isinstance(row, dict):
            return RecordKind.OTHER

        role = row.get("role")
        if role == "tool":
            return RecordKind.TOOL
        if role in _MESSAGE_ROLES:
            content = row.get("content")
            if role == "user" and isinstance(content, str):
                content = DELIVERY_PATTERN.sub("", content).strip()
            if content:
                return RecordKind.MESSAGE
            if row.get("tool_calls"):
                return RecordKind.TOOL
        return RecordKind.OTHER

    def sanitize(self, path: Path, record: str) -> str:
        """Keep merged user input while excluding generated retrieval context."""
        row = json.loads(record)
        content = row.get("content")
        if row.get("role") == "user" and isinstance(content, str) and DELIVERY_PATTERN.search(content):
            row["content"] = DELIVERY_PATTERN.sub("", content).strip()
            return json.dumps(row, ensure_ascii=False)
        return record

    def project_track(self, clean: str, track: TranscriptTrack) -> str | None:
        return project_hermes_record(clean, track)

    def timestamp(self, record: str) -> str | None:
        """Hermes stamps rows with epoch seconds; the cursor file wants a string."""
        try:
            value = json.loads(record).get("timestamp")
        except (json.JSONDecodeError, AttributeError):
            return None
        if isinstance(value, (int, float)):
            return datetime.datetime.fromtimestamp(value, tz=datetime.UTC).isoformat()
        return value if isinstance(value, str) else None
