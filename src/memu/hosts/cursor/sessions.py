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

import contextlib
import datetime
import hashlib
import json
import logging
import os
import sqlite3
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

from memu.hosts.base import RecordKind, TranscriptRead, TranscriptReadError, TranscriptSource
from memu.hosts.cursor.submissions import Submission, read_submissions, receipt_sessions
from memu.hosts.cursor.turns import Turn, match_submission_identity, prompt_digest, transcript_turns, uses_end_markers

logger = logging.getLogger(__name__)

SESSION_DIR = "~/.cursor/projects"
_COMPOSER_PREFIX = "composerData:"
_BUBBLE_PREFIX = "bubbleId:"
_COMPOSER_VIRTUAL_DIR = "__composer__"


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


def _checkpoint_set(checkpoint: dict[str, object], key: str) -> set[str]:
    values = checkpoint.get(key)
    return {value for value in values if isinstance(value, str)} if isinstance(values, list) else set()


def _checkpoint_int(checkpoint: dict[str, object], key: str, default: int) -> int:
    value = checkpoint.get(key)
    return value if isinstance(value, int) else default


def _resume_offset(
    content: list[tuple[int, str]], num_records: int, previous: dict[str, object] | None
) -> tuple[int, str, bool, bool]:
    """Find committed content while ignoring trailing non-conversation records."""
    checkpoint = previous or {}
    previous_count = checkpoint.get("content_lines")
    previous_digest = checkpoint.get("content_sha256")
    digest = hashlib.sha256()
    start = 0 if previous is None else num_records
    prefix_verified = previous is None
    legacy_boundary = False
    if previous is not None and previous_count is None and previous_digest is None:
        legacy_lines = checkpoint.get("lines")
        if isinstance(legacy_lines, int) and legacy_lines >= 0:
            start = min(legacy_lines, num_records)
            legacy_boundary = True
    for count, (index, record) in enumerate(content):
        if count == previous_count and digest.hexdigest() == previous_digest:
            start = index
            prefix_verified = True
        digest.update(record.encode("utf-8"))
        digest.update(b"\n")

    if len(content) == previous_count and digest.hexdigest() == previous_digest:
        prefix_verified = True

    return start, digest.hexdigest(), prefix_verified, legacy_boundary


@dataclass(frozen=True)
class _WaitingTurn:
    turn: Turn
    receipt: str
    completed: bool
    requires_end: bool


@dataclass
class _SubmissionRead:
    edits: dict[Turn, int] = field(default_factory=dict)
    waiting: list[_WaitingTurn] = field(default_factory=list)
    receipts: set[str] = field(default_factory=set)
    retired: set[str] = field(default_factory=set)


def _is_older_submission(submission: Submission, turn: Turn, checkpoint: dict[str, object]) -> bool:
    if 0 < submission.submitted_ns < _checkpoint_int(checkpoint, "submitted_through", 0):
        return True
    number = _checkpoint_int(checkpoint, "numbered_through", -1)
    # A newer turn can be processed without a hook. The older receipt's
    # before-submit snapshot tells us whether that later turn was already visible.
    return (
        submission.observed_number is not None
        and submission.observed_number < number
        and turn.number is not None
        and turn.number < number
    )


def _unhooked_suffix(
    turns: list[Turn], checkpoint: dict[str, object], start: int, handled: set[str], excluded: set[str]
) -> list[Turn]:
    previous_number = _checkpoint_int(checkpoint, "numbered_through", -1)
    anchor = max(
        (turn.end for turn in turns if turn.user_key == checkpoint.get("last_delivered_user") and turn.key in handled),
        default=-1,
    )
    return [
        turn
        for turn in turns
        if turn.start < start
        and turn.key not in handled
        and turn.identity not in excluded
        and (
            (previous_number >= 0 and turn.number is not None and turn.number > previous_number)
            or (turn.number is None and anchor >= 0 and turn.start >= anchor)
        )
    ]


def _save_turn_order(
    cursor: dict[str, object],
    checkpoint: dict[str, object],
    turns: list[Turn],
    excluded: set[str],
    selected: set[int],
    start: int,
    submissions: _SubmissionRead,
) -> None:
    numbered = _checkpoint_int(checkpoint, "numbered_through", -1)
    for turn in turns:
        if turn.number is None or turn.identity in excluded or not turn.is_ready(requires_end=True):
            continue
        if turn.end > start or turn.start in selected:
            numbered = max(numbered, turn.number)
    if numbered >= 0:
        cursor["numbered_through"] = numbered
    submitted = max(
        (stamp for turn, stamp in submissions.edits.items() if turn.identity not in excluded),
        default=0,
    )
    submitted = max(submitted, _checkpoint_int(checkpoint, "submitted_through", 0))
    if submitted:
        cursor["submitted_through"] = submitted


def _excluded_turns(turns: list[Turn], retired: set[str], edits: list[Turn]) -> set[str]:
    if not retired:
        return set()
    retired_records = {identity.rsplit(":", 1)[0] for identity in retired}
    confirmed = {turn.identity for turn in edits}
    # A repeated numbered record can be a copy of a retired generation. An
    # independently confirmed submission can still reuse the same raw prompt.
    return retired | {
        turn.identity
        for turn in turns
        if turn.numbered and turn.user_key in retired_records and turn.identity not in confirmed
    }


def _retire_incomplete_turns(
    turns: list[Turn],
    edits: list[Turn],
    waiting: list[_WaitingTurn],
    handled: set[str],
    retired: set[str],
    start: int,
) -> set[str]:
    """Only retire an incomplete reply when newer complete evidence can be delivered."""
    confirmed = {turn.start for turn in edits}
    excluded = _excluded_turns(turns, retired, edits)
    newest = max(
        (
            turn.start
            for turn in turns
            if turn.identity not in excluded
            and turn.key not in handled
            and turn.is_ready(requires_end=True)
            and (turn.start >= start or turn.start in confirmed)
        ),
        default=-1,
    )
    receipts = set()
    for item in waiting:
        turn = item.turn
        if item.requires_end and turn.end_status is None and turn.start < newest:
            retired.add(turn.identity)
            receipts.add(item.receipt)
    return receipts


def _must_wait_for_turn(
    waiting: list[_WaitingTurn], excluded: set[str], handled: set[str], continued_turn: Turn | None, start: int
) -> bool:
    return any(
        item.turn.identity not in excluded
        and (
            (item.completed and item.requires_end)
            or (item.turn.start < start and item.turn.key not in handled and item.turn != continued_turn)
        )
        for item in waiting
    )


def _excluded_records(turns: list[Turn], excluded: set[str], num_records: int) -> set[int]:
    if not excluded:
        return set()
    skipped: set[int] = set()
    for index, turn in enumerate(turns):
        if turn.identity in excluded:
            skipped.update(range(turn.start, turn.end))
        if turn.end_status is not None:
            # Assistant records after a terminal marker and before another
            # prompt have no turn to attach to.
            next_prompt = turns[index + 1].start if index + 1 < len(turns) else num_records
            skipped.update(range(turn.end, next_prompt))
    return skipped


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
        self._receipt_sessions: set[str] = set()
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
        if self._needs_receipts(path):
            # A receipt can arrive without changing transcript mtime. A quiet
            # session must not stop scanning the other receipt-bearing chats.
            return f"receipt:{self.key(path)}"
        return "composer" if path in self._composer_paths else "agent-transcripts"

    def _needs_receipts(self, path: Path) -> bool:
        return prompt_digest(self.session_id(path)) in self._receipt_sessions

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
        self._receipt_sessions = receipt_sessions(self._submissions_base) if self._submissions_base else set()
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

    def submission_snapshot(
        self, session_id: str, transcript: object, prompt: str
    ) -> tuple[list[Turn], bool, int] | None:
        """Read matching turns from the same transcript seen by the hook."""
        try:
            if isinstance(transcript, str) and transcript:
                path = Path(transcript)
                records = self.read_records(path) if path.is_file() else []
            elif self._composer_db is not None and self._composer_db.is_file():
                records = self._read_composer_records(session_id)
            else:
                return None
        except (TranscriptReadError, ValueError) as exc:
            logger.warning("could not read Cursor transcript for a submission: %s", exc)
            return None
        turns = transcript_turns(self._content_records(records), records)
        number = max((turn.number for turn in turns if turn.number is not None), default=-1)
        return [turn for turn in turns if turn.prompt == prompt], uses_end_markers(turns), number

    def _content_records(self, records: list[str]) -> list[tuple[int, str]]:
        return [(index, row) for index, row in enumerate(records) if self.classify(row) is not RecordKind.OTHER]

    def read_incremental(self, path: Path, previous: dict[str, object] | None) -> TranscriptRead:
        """Resume a verified prefix and submit identifiable edits once."""
        records = self.read_records(path)
        content = self._content_records(records)
        checkpoint = previous or {}
        start, content_digest, prefix_verified, legacy_boundary = _resume_offset(content, len(records), previous)
        turns = transcript_turns(content, records)
        handled = _checkpoint_set(checkpoint, "handled_turns")
        submissions = self._submission_turns(path, turns, content, checkpoint)
        edits, waiting = list(submissions.edits), submissions.waiting
        potential_edits = {turn.key for turn in edits} | {item.turn.key for item in waiting}

        if "handled_turns" not in checkpoint and (prefix_verified or legacy_boundary):
            # A legacy checkpoint knows the delivered offset. A submission
            # observed during migration can still identify a revision of it.
            handled.update(turn.key for turn in turns if turn.end <= start and turn.key not in potential_edits)
        last_delivered_user = checkpoint.get("last_delivered_user")
        continued_turn = next(
            (
                turn
                for turn in turns
                if prefix_verified and turn.start < start < turn.end and turn.user_key == last_delivered_user
            ),
            None,
        )
        retired = _checkpoint_set(checkpoint, "retired_turns") | submissions.retired
        candidates = _unhooked_suffix(turns, checkpoint, start, handled, _excluded_turns(turns, retired, edits))
        has_end_markers = uses_end_markers(turns)
        recovered = [turn for turn in candidates if turn.is_ready(has_end_markers)]
        waiting = [item for item in waiting if item.turn not in recovered]
        submissions.receipts.update(
            _retire_incomplete_turns(turns, edits + recovered, waiting, handled, retired, start)
        )
        excluded = _excluded_turns(turns, retired, edits)
        waiting_for_suffix = any(turn.end_status is None for turn in candidates) and not recovered and not edits
        # A complete rewrite still waits for its stop. An incomplete reply
        # retires once a newer complete turn can be delivered, so waiting on
        # the older reply cannot block or roll back that newer evidence.
        if waiting_for_suffix or _must_wait_for_turn(waiting, excluded, handled, continued_turn, start):
            return TranscriptRead(
                records=records, start=len(records), cursor=checkpoint, checkpoint_only=previous is not None
            )

        selected: set[int] = set()
        for turn in edits + recovered:
            if turn.key not in handled and turn != continued_turn and turn.identity not in excluded:
                selected.update(range(turn.start, turn.end))
            handled.add(turn.key)
        last_delivered_user = next(
            (
                turn.user_key
                for turn in reversed(turns)
                if turn.identity not in excluded and (turn.start >= start or turn.start in selected)
            ),
            last_delivered_user,
        )

        # For a verified append, the records before start have already been
        # offered. Track the full turn so a later stop cannot replay it.
        if prefix_verified or legacy_boundary:
            handled.update(turn.key for turn in turns if turn.end > start and turn.answered)

        cursor: dict[str, object] = {
            "lines": len(records),
            "content_lines": len(content),
            "content_sha256": content_digest,
            "handled_turns": sorted(handled),
            "last_delivered_user": last_delivered_user,
            "acknowledged_submissions": sorted(submissions.receipts),
        }
        _save_turn_order(cursor, checkpoint, turns, excluded, selected, start, submissions)
        if retired:
            cursor["retired_turns"] = sorted(retired)
        skipped = _excluded_records(turns, excluded, len(records))
        if selected or skipped:
            records = [
                record
                for index, record in enumerate(records)
                if index not in skipped and (index >= start or index in selected)
            ]
            start = 0
        return TranscriptRead(
            records=records,
            start=start,
            cursor=cursor,
            checkpoint_only=start == len(records)
            and any(checkpoint.get(key) != value for key, value in cursor.items()),
        )

    def _submission_turns(
        self, path: Path, turns: list[Turn], content: list[tuple[int, str]], checkpoint: dict[str, object]
    ) -> _SubmissionRead:
        observed = _SubmissionRead()
        if self._submissions_base is None:
            return observed
        acknowledged = _checkpoint_set(checkpoint, "acknowledged_submissions")
        observed.receipts.update(acknowledged)
        transcript_has_end_markers = uses_end_markers(turns)
        for submission in read_submissions(self._submissions_base, self.session_id(path), path):
            ident = submission.path.stem
            completed = submission.path.suffix == ".json"
            if ident in acknowledged:
                # A retired submission can still be pending. Keep its
                # acknowledgement until its eventual stop has been consumed.
                if completed:
                    with contextlib.suppress(OSError):
                        submission.path.unlink(missing_ok=True)
                        observed.receipts.discard(ident)
                continue

            if submission.prior_turns is None:
                continue
            candidates = self._turn_candidates(turns, submission, content)
            if len(candidates) != 1:
                continue
            turn = candidates[0]
            requires_end = submission.requires_end or transcript_has_end_markers
            if _is_older_submission(submission, turn, checkpoint):
                observed.retired.add(turn.identity)
                observed.receipts.add(ident)
            elif completed and turn.is_ready(requires_end):
                observed.edits[turn] = max(submission.submitted_ns, observed.edits.get(turn, 0))
                observed.receipts.add(ident)
            elif completed and turn.end_status is not None:
                # A terminal failure must not block later turns in this chat.
                observed.receipts.add(ident)
            else:
                observed.waiting.append(_WaitingTurn(turn, ident, completed, requires_end))
        return observed

    def _turn_candidates(self, turns: list[Turn], submission: Submission, content: list[tuple[int, str]]) -> list[Turn]:
        prior = submission.prior_turns or ()
        candidates = [turn for turn in turns if turn.prompt == submission.prompt and turn.key not in prior]
        if submission.identity is not None:
            candidates = match_submission_identity(candidates, submission.identity)
        if submission.turn is not None:
            candidates = self._match_bound_turn(candidates, submission.turn, content)
        return candidates

    @staticmethod
    def _match_bound_turn(candidates: list[Turn], bound: str, content: list[tuple[int, str]]) -> list[Turn]:
        exact = [turn for turn in candidates if turn.key == bound]
        # An older receipt can contain a partial reply's digest. Keep it scoped
        # to that exact prefix rather than matching by prompt text again.
        return exact or [turn for turn in candidates if turn.extends(bound, content)]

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
