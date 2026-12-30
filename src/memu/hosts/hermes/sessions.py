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

The line-count cursor stays sound: messages are append-only per session, and
sessions are discovered most-recently-active first, so the scan's early stop at
the first unchanged session cannot hide newer content.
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

from memu.hosts.base import RecordKind, TranscriptRead, TranscriptSource, TranscriptTrack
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


def _branch_parent(conn: sqlite3.Connection, session: str) -> str | None:
    """A parent link alone can also mean compression or delegation."""
    columns = {info[1] for info in conn.execute("PRAGMA table_info(sessions)")}
    if not {"id", "parent_session_id", "model_config"} <= columns:
        return None
    row = conn.execute("SELECT parent_session_id, model_config FROM sessions WHERE id = ?", (session,)).fetchone()
    if not row:
        return None
    parent, config = row
    if not isinstance(parent, str) or not parent or parent == session:
        return None
    try:
        metadata = json.loads(config or "{}")
    except (TypeError, ValueError):
        return None
    if not isinstance(metadata, dict):
        return None
    if "_branched_from" in metadata:
        return parent if metadata["_branched_from"] == parent else None

    # Older Hermes versions and the session fork API mark the parent instead.
    if {"started_at", "ended_at", "end_reason"} <= columns and conn.execute(
        "SELECT 1 FROM sessions p JOIN sessions c ON c.parent_session_id = p.id "
        "WHERE c.id = ? AND p.end_reason = 'branched' AND c.started_at >= p.ended_at",
        (session,),
    ).fetchone():
        return parent
    return None


def _identity(row: tuple[Any, ...]) -> tuple[Any, ...]:
    # Hermes trims text when restoring a conversation for /branch.
    role, content, *tools_and_time = row
    if role in _MESSAGE_ROLES and isinstance(content, str):
        content = content.strip()
    return role, content, *tools_and_time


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
            rows = conn.execute(
                f"SELECT {', '.join(_ROW_COLUMNS)} FROM messages WHERE session_id = ? ORDER BY id",  # noqa: S608
                (path.name,),
            ).fetchall()
        return [
            json.dumps(
                {column: value for column, value in zip(_ROW_COLUMNS, row, strict=True) if value is not None},
                ensure_ascii=False,
            )
            for row in rows
        ]

    def read_for_prepare(self, path: Path, manifest: dict[str, dict[str, object]]) -> TranscriptRead:
        read = super().read_for_prepare(path, manifest)
        if not manifest or not read.changed:
            return read

        with self._connect() as conn:
            parent = _branch_parent(conn, path.name)
            cursor = manifest.get(parent) if parent else None
            lines = cursor.get("lines") if isinstance(cursor, dict) else None
            if not isinstance(lines, int) or lines <= 0:
                return read
            rows = conn.execute(
                f"SELECT {', '.join(_ROW_COLUMNS)} FROM messages WHERE session_id = ? ORDER BY id LIMIT ?",  # noqa: S608
                (parent, lines),
            )
            # Restored conversations can omit inactive rows. Match in order,
            # including the original timestamp, and stop at the first new turn.
            for index, record in enumerate(read.records):
                message = json.loads(record)
                if not isinstance(message.get("timestamp"), (float, int)):
                    break
                identity = _identity(tuple(message.get(column) for column in _ROW_COLUMNS))
                if not any(_identity(row) == identity for row in rows):
                    break
                # Preserve physical offsets even for a branch containing only copies.
                read.records[index] = "{}"
        return read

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
