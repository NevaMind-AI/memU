"""Cursor's session logs: CLI ``agent-transcripts`` JSONL and IDE Composer ``state.vscdb``.

The whole of what makes this host Cursor. Everything the bridging task does with
these records is host-agnostic and lives in :mod:`memu.hosts.bridging`.

Cursor writes transcripts in two places:

1. **Cursor Agent** (``cursor-agent`` CLI and background agents):
   ``~/.cursor/projects/<escaped-cwd>/agent-transcripts/<id>/<id>.jsonl``
2. **Cursor IDE Composer**: global SQLite KV store
   ``<Cursor User Data>/globalStorage/state.vscdb`` (``cursorDiskKV`` entries
   ``composerData:<id>`` and ``bubbleId:<id>:<bubbleId>``).
"""

from __future__ import annotations

import datetime
import hashlib
import json
import logging
import os
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any, ClassVar

from memu.hosts.base import RecordKind, TranscriptRead, TranscriptReadError, TranscriptSource
from memu.hosts.cursor.submissions import completed_prompts, prompt_digest

logger = logging.getLogger(__name__)

SESSION_DIR = "~/.cursor/projects"
_COMPOSER_PREFIX = "composerData:"
_BUBBLE_PREFIX = "bubbleId:"
_COMPOSER_VIRTUAL_DIR = "__composer__"
_USER_QUERY = re.compile(r"(?:<timestamp>[^\n]*</timestamp>\s*)?<user_query>\s*([\s\S]*?)\s*</user_query>")


def composer_state_db_path() -> Path:
    """Resolve the Cursor IDE global Composer store."""
    explicit = os.environ.get("CURSOR_STATE_DB", "").strip()
    if explicit:
        return Path(os.path.expandvars(explicit)).expanduser()
    user_data = os.environ.get("CURSOR_USER_DATA_DIR", "").strip()
    if user_data:
        return Path(os.path.expandvars(user_data)).expanduser() / "globalStorage" / "state.vscdb"
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "Cursor" / "User"
    elif sys.platform == "win32":
        appdata = os.environ.get("APPDATA", "").strip()
        root = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
        base = root / "Cursor" / "User"
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
        config_root = Path(os.path.expanduser(xdg)) if xdg else Path.home() / ".config"
        base = config_root / "Cursor" / "User"
    return base / "globalStorage" / "state.vscdb"


def _parse_epoch_seconds(value: object) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return float(value) / 1000.0 if value > 1e12 else float(value)
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return 0.0
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=datetime.UTC)
        return parsed.timestamp()
    return 0.0


class CursorTranscriptSource(TranscriptSource):
    """Cursor writes one JSON object per line: ``{"role": …, "message": {"content": […]}}``.

    A record is a conversation turn when its content carries a ``text`` block
    (user queries, and the assistant's prose — which often shares a record with
    the ``tool_use`` blocks it narrates), and a tool record when it carries only
    ``tool_use``/``tool_result`` blocks. IDE Composer bubbles stored in
    ``state.vscdb`` are projected into the same record shape so ``classify`` stays
    container-agnostic.
    """

    name: ClassVar[str] = "cursor"

    def __init__(
        self,
        session_dir: str | Path = SESSION_DIR,
        composer_db: str | Path | None = None,
        *,
        submissions_base: Path | None = None,
    ) -> None:
        target = Path(os.path.expanduser(str(session_dir)))
        self._composer_paths: dict[Path, str] = {}
        self._submissions_base = submissions_base
        if target.suffix.casefold() in {".vscdb", ".db", ".sqlite"} or (
            target.is_file() and target.name == "state.vscdb"
        ):
            self._root = target.parent
            self._jsonl_enabled = False
            self._composer_db: Path | None = target
            return

        self._root = target
        self._jsonl_enabled = True
        if composer_db is not None:
            self._composer_db = Path(os.path.expanduser(str(composer_db)))
        elif os.environ.get("CURSOR_STATE_DB", "").strip() or os.environ.get("CURSOR_USER_DATA_DIR", "").strip():
            self._composer_db = composer_state_db_path()
        elif (self._root / "state.vscdb").is_file():
            self._composer_db = self._root / "state.vscdb"
        elif self._root == Path(os.path.expanduser(SESSION_DIR)):
            self._composer_db = composer_state_db_path()
        else:
            self._composer_db = None

    def root(self) -> Path:
        return self._root

    def bind_workspace(self, base: Path) -> None:
        self._submissions_base = base

    def exists(self) -> bool:
        return (self._jsonl_enabled and self._root.is_dir()) or (
            self._composer_db is not None and self._composer_db.is_file()
        )

    def scan_region(self, path: Path) -> str:
        return "composer" if path in self._composer_paths else "agent-transcripts"

    def key(self, path: Path) -> str:
        composer_id = self._composer_paths.get(path)
        if composer_id is not None:
            return f"composer/{composer_id}"
        return super().key(path)

    def session_id(self, path: Path) -> str:
        composer_id = self._composer_paths.get(path)
        if composer_id is not None:
            return composer_id
        return path.stem

    def _composer_virtual_path(self, composer_id: str) -> Path:
        return self._root / _COMPOSER_VIRTUAL_DIR / f"{composer_id}.json"

    def _connect(self, db: Path) -> sqlite3.Connection:
        return sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)

    def _query(self, db: Path, sql: str, *args: object) -> list[tuple[Any, ...]]:
        try:
            conn = self._connect(db)
        except sqlite3.Error as exc:
            raise TranscriptReadError(db, exc) from exc
        try:
            return conn.execute(sql, args).fetchall()
        except sqlite3.Error as exc:
            raise TranscriptReadError(db, exc) from exc
        finally:
            conn.close()

    def _discover_composers(self) -> list[tuple[float, Path]]:
        db = self._composer_db
        if db is None or not db.is_file():
            return []
        try:
            rows = self._query(db, "SELECT key, value FROM cursorDiskKV WHERE key LIKE 'composerData:%'")
        except TranscriptReadError as exc:
            logger.warning("skipping unreadable Cursor Composer store %s: %s", db, exc.cause)
            return []

        db_mtime = db.stat().st_mtime
        found: list[tuple[float, Path]] = []
        for raw_key, raw_value in rows:
            if not isinstance(raw_key, str) or not isinstance(raw_value, str):
                continue
            try:
                composer = json.loads(raw_value)
            except json.JSONDecodeError:
                continue
            if not isinstance(composer, dict):
                continue
            composer_id = composer.get("composerId")
            if not isinstance(composer_id, str) or not composer_id.strip():
                composer_id = raw_key[len(_COMPOSER_PREFIX) :]
            heads = composer.get("fullConversationHeadersOnly") or composer.get("conversation") or []
            if not isinstance(heads, list) or not heads:
                continue
            ts = _parse_epoch_seconds(composer.get("lastUpdatedAt")) or _parse_epoch_seconds(composer.get("createdAt"))
            vpath = self._composer_virtual_path(composer_id)
            self._composer_paths[vpath] = composer_id
            found.append((ts or db_mtime, vpath))
        return found

    def discover(self) -> list[Path]:
        """Discover ``agent-transcripts`` JSONL files and IDE Composer chats, newest-first."""
        entries: list[tuple[float, Path]] = []
        if self._jsonl_enabled and self._root.is_dir():
            for path in self._root.glob("*/agent-transcripts/**/*.jsonl"):
                if path.is_file():
                    entries.append((path.stat().st_mtime, path))

        self._composer_paths = {}
        entries.extend(self._discover_composers())
        entries.sort(key=lambda item: item[0], reverse=True)
        return [path for _, path in entries]

    def _load_composer_bubbles(self, db: Path, composer_id: str, heads: list[Any]) -> dict[str, dict[str, Any]]:
        if not any(isinstance(h, dict) and "text" not in h and isinstance(h.get("bubbleId"), str) for h in heads):
            return {}
        bubbles: dict[str, dict[str, Any]] = {}
        bubble_rows = self._query(
            db,
            "SELECT key, value FROM cursorDiskKV WHERE key LIKE ?",
            f"{_BUBBLE_PREFIX}{composer_id}:%",
        )
        for key, value in bubble_rows:
            if not isinstance(key, str) or not isinstance(value, str):
                continue
            try:
                parsed = json.loads(value)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                bubbles[key] = parsed
        return bubbles

    @staticmethod
    def _composer_bubble_to_record(bubble: dict[str, Any]) -> str | None:
        bubble_type = bubble.get("type")
        if bubble_type == 1:
            role = "user"
        elif bubble_type == 2:
            role = "assistant"
        else:
            return None

        blocks: list[dict[str, Any]] = []
        text = bubble.get("text")
        if isinstance(text, str) and text.strip():
            blocks.append({"type": "text", "text": text})
        tool_data = bubble.get("toolFormerData")
        if bubble_type == 2 and isinstance(tool_data, dict) and tool_data:
            blocks.append({
                "type": "tool_use",
                "name": str(tool_data.get("name") or "tool"),
                "input": tool_data.get("rawArgs") or tool_data.get("params") or {},
            })
        if not blocks:
            return None

        record: dict[str, Any] = {"role": role, "message": {"content": blocks}}
        if bubble.get("createdAt") is not None:
            record["timestamp"] = bubble["createdAt"]
        return json.dumps(record, ensure_ascii=False)

    def _read_composer_records(self, composer_id: str) -> list[str]:
        db = self._composer_db
        if db is None:
            return []
        composer_rows = self._query(
            db,
            "SELECT value FROM cursorDiskKV WHERE key = ?",
            f"{_COMPOSER_PREFIX}{composer_id}",
        )
        if not composer_rows or not isinstance(composer_rows[0][0], str):
            return []
        try:
            composer = json.loads(composer_rows[0][0])
        except json.JSONDecodeError as exc:
            raise TranscriptReadError(db, exc) from exc
        if not isinstance(composer, dict):
            return []

        heads = composer.get("fullConversationHeadersOnly") or composer.get("conversation") or []
        if not isinstance(heads, list):
            return []

        bubbles = self._load_composer_bubbles(db, composer_id, heads)
        records: list[str] = []
        for head in heads:
            if not isinstance(head, dict):
                continue
            bubble = head if "text" in head else bubbles.get(f"{_BUBBLE_PREFIX}{composer_id}:{head.get('bubbleId')}")
            if bubble is None:
                continue
            serialized = self._composer_bubble_to_record(bubble)
            if serialized is not None:
                records.append(serialized)
        return records

    def read_records(self, path: Path) -> list[str]:
        composer_id = self._composer_paths.get(path)
        if composer_id is not None:
            return self._read_composer_records(composer_id)
        return super().read_records(path)

    def read_incremental(self, path: Path, previous: dict[str, object] | None) -> TranscriptRead:
        """Resume a verified prefix, or use completed submissions to recover edits."""
        records = self.read_records(path)
        checkpoint = previous or {}
        previous_count = checkpoint.get("content_lines")
        previous_digest = checkpoint.get("content_sha256")
        digest = hashlib.sha256()
        content_lines = 0
        # A rewritten prefix needs a completed submission to identify an edit.
        start = 0 if previous is None else len(records)
        if previous is not None and previous_count is None and previous_digest is None:
            # Keep the legacy boundary for the first read so an unread suffix
            # is still offered, without replaying the already-processed prefix.
            legacy_lines = checkpoint.get("lines")
            if isinstance(legacy_lines, int) and legacy_lines >= 0:
                start = min(legacy_lines, len(records))
        for index, record in enumerate(records):
            # Cursor may replace trailing metadata when it appends a turn.
            if self.classify(record) is RecordKind.OTHER:
                continue
            if content_lines == previous_count and digest.hexdigest() == previous_digest:
                start = index
            digest.update(record.encode("utf-8"))
            digest.update(b"\n")
            content_lines += 1

        content_digest = digest.hexdigest()
        if content_lines == previous_count and content_digest == previous_digest:
            start = len(records)
        after = checkpoint.get("submission_ns", 0)
        after = after if isinstance(after, int) else 0
        confirmed, confirmed_through = self._confirmed_turns(path, records, after)
        cursor = {
            "lines": len(records),
            "content_lines": content_lines,
            "content_sha256": content_digest,
            "submission_ns": confirmed_through,
        }
        if confirmed:
            selected = [record for index, record in enumerate(records) if index >= start or index in confirmed]
            return TranscriptRead(records=selected, start=0, cursor=cursor)

        return TranscriptRead(
            records=records,
            start=start,
            cursor=cursor,
            checkpoint_only=start == len(records)
            and any(checkpoint.get(key) != value for key, value in cursor.items()),
        )

    def _confirmed_turns(self, path: Path, records: list[str], after: int) -> tuple[set[int], int]:
        if self._submissions_base is None:
            return set(), after
        receipts = list(completed_prompts(self._submissions_base, self.session_id(path), path, after=after))
        if not receipts:
            return set(), after

        turns: list[tuple[int, str]] = []
        for index, record in enumerate(records):
            if self.classify(record) is not RecordKind.MESSAGE:
                continue
            entry = json.loads(record)
            if entry.get("role") != "user":
                continue
            content = entry["message"]["content"]
            text = (
                content
                if isinstance(content, str)
                else "\n".join(
                    block["text"]
                    for block in content
                    if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str)
                )
            )
            wrapped = _USER_QUERY.fullmatch(text.strip())
            turns.append((index, prompt_digest(wrapped[1] if wrapped else text)))

        selected: set[int] = set()
        for digest, submitted in receipts:
            matches = [position for position, (_, turn_digest) in enumerate(turns) if turn_digest == digest]
            if len(matches) != 1:
                continue
            position = matches[0]
            start = turns[position][0]
            end = turns[position + 1][0] if position + 1 < len(turns) else len(records)
            # A stop receipt can arrive before the transcript flush. The next
            # run must still be able to match the completed user/assistant pair.
            if not any(self.classify(record) is not RecordKind.OTHER for record in records[start + 1 : end]):
                continue
            selected.update(range(start, end))
            after = max(after, submitted)
        return selected, after

    def timestamp(self, record: str) -> str | None:
        try:
            value = json.loads(record).get("timestamp")
        except (json.JSONDecodeError, AttributeError):
            return None
        if isinstance(value, str):
            return value
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            seconds = float(value) / 1000.0 if value > 1e12 else float(value)
            return datetime.datetime.fromtimestamp(seconds, tz=datetime.UTC).isoformat()
        return None

    def classify(self, record: str) -> RecordKind:
        try:
            entry = json.loads(record)
        except json.JSONDecodeError:
            return RecordKind.OTHER
        if not isinstance(entry, dict) or entry.get("role") not in ("user", "assistant"):
            return RecordKind.OTHER

        message = entry.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, str):
            return RecordKind.MESSAGE
        if not isinstance(content, list):
            return RecordKind.OTHER

        kinds = {block["type"] for block in content if isinstance(block, dict) and isinstance(block.get("type"), str)}
        if "text" in kinds:
            return RecordKind.MESSAGE
        if kinds & {"tool_use", "tool_result"}:
            return RecordKind.TOOL
        return RecordKind.OTHER
