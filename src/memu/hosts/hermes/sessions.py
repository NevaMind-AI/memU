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

import contextlib
import datetime
import json
import os
import re
import sqlite3
import sys
from collections.abc import Mapping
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


def _record_signature(record: str) -> tuple[Any, ...] | None:
    try:
        row = json.loads(record)
    except json.JSONDecodeError:
        return None
    if not isinstance(row, dict):
        return None
    role, content, tool_calls = row.get("role"), row.get("content"), row.get("tool_calls")
    if isinstance(content, str) and role in _MESSAGE_ROLES:
        content = (DELIVERY_PATTERN.sub("", content) if role == "user" else content).strip()
    if isinstance(tool_calls, str):
        with contextlib.suppress(json.JSONDecodeError):
            tool_calls = json.dumps(json.loads(tool_calls), sort_keys=True)
    return (role, content, row.get("tool_call_id"), tool_calls, row.get("tool_name"))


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

    def _read_session_records(self, conn: sqlite3.Connection, session_id: str, limit: int | None = None) -> list[str]:
        sql = f"SELECT {', '.join(_ROW_COLUMNS)} FROM messages WHERE session_id = ? ORDER BY id"  # noqa: S608
        params: tuple[object, ...] = (session_id,) if limit is None else (session_id, limit)
        rows = conn.execute(sql + ("" if limit is None else " LIMIT ?"), params).fetchall()
        return [
            json.dumps(
                {col: val for col, val in zip(_ROW_COLUMNS, row, strict=True) if val is not None},
                ensure_ascii=False,
            )
            for row in rows
        ]

    def read_records(self, path: Path) -> list[str]:
        """One session's message rows, in insertion order, as JSON lines."""
        with contextlib.closing(self._connect()) as conn:
            return self._read_session_records(conn, path.name)

    def _branch_parent(self, conn: sqlite3.Connection, session_id: str) -> str | None:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(sessions)").fetchall()}
        if not {"id", "parent_session_id"}.issubset(cols):
            return None
        select = "parent_session_id, model_config" if "model_config" in cols else "parent_session_id"
        row = conn.execute(f"SELECT {select} FROM sessions WHERE id = ?", (session_id,)).fetchone()  # noqa: S608
        if row is None:
            return None
        if len(row) > 1 and isinstance(row[1], str):
            with contextlib.suppress(json.JSONDecodeError):
                cfg = json.loads(row[1])
                if isinstance(cfg, dict) and isinstance(src := cfg.get("_branched_from"), str) and src:
                    return src
        if isinstance(row[0], str) and row[0] and "end_reason" in cols:
            parent = conn.execute("SELECT end_reason FROM sessions WHERE id = ?", (row[0],)).fetchone()
            return row[0] if parent is not None and parent[0] == "branched" else None
        return None

    def branch_start(self, path: Path, records: list[str], manifest: Mapping[str, Any]) -> int:
        """Skip copied parent prefix already processed in a ``/branch`` ancestor."""
        if not records or not self.exists():
            return 0
        with contextlib.closing(self._connect()) as conn:
            visited, parent_records = {current := self.session_id(path)}, []
            while (parent_id := self._branch_parent(conn, current)) and parent_id not in visited:
                visited.add(parent_id)
                entry = manifest.get(parent_id)
                lines = entry.get("lines") if isinstance(entry, dict) else None
                if isinstance(lines, int) and not isinstance(lines, bool) and lines > 0:
                    parent_records = self._read_session_records(conn, parent_id, lines)
                    break
                current = parent_id
        p_idx = c_idx = matched = 0
        while c_idx < len(records) and p_idx < len(parent_records):
            if self.classify(records[c_idx]) is RecordKind.OTHER:
                c_idx += 1
                continue
            while p_idx < len(parent_records) and self.classify(parent_records[p_idx]) is RecordKind.OTHER:
                p_idx += 1
            if p_idx >= len(parent_records) or _record_signature(parent_records[p_idx]) != _record_signature(
                records[c_idx]
            ):
                break
            p_idx, c_idx = p_idx + 1, c_idx + 1
            matched = c_idx
        return matched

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
