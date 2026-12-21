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
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, ClassVar

from memu.hosts.base import RecordKind, TranscriptRead, TranscriptReadError, TranscriptSource, TranscriptTrack
from memu.hosts.bridging.dehydrate import project_message_envelope
from memu.hosts.cursor.ordered import (
    OrderedTurn,
    native_reply_complete,
    read_ordered_turns,
    records_for_turn,
    saved_replies,
    supports_native_order,
)
from memu.hosts.cursor.submissions import (
    Submission,
    discard_delivered_receipts,
    has_submission,
    native_completion,
    read_submissions,
    receipt_sessions,
    unmatched_stops,
)
from memu.hosts.cursor.turns import (
    NS_PER_MINUTE,
    Turn,
    match_submission_identity,
    prompt_digest,
    transcript_turns,
    uses_end_markers,
)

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


def _reply_fingerprint(records: list[str]) -> str | None:
    text: list[str] = []
    for row in records:
        try:
            record = json.loads(row)
        except json.JSONDecodeError:
            continue
        if not isinstance(record, dict) or record.get("role") != "assistant":
            continue
        message = record.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, str):
            text.append(content)
        elif isinstance(content, list):
            text.extend(
                block["text"]
                for block in content
                if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str)
            )
    normalized = " ".join(" ".join(text).split())
    return prompt_digest(normalized) if normalized else None


def _exchange_fingerprint(prompt_hash: str, records: list[str]) -> str | None:
    reply = _reply_fingerprint(records)
    return f"{prompt_hash}:{reply}" if reply is not None else None


def _native_checkpoint_token(checkpoint: dict[str, object]) -> str:
    return f"{checkpoint.get('native_through_ms')}:{checkpoint.get('native_export_anchor')}"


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
class _DeliveredTurn:
    """Last delivered timestamped prompt and its position in the transcript."""

    identity: str
    position: int
    minute: int
    submitted_ns: int = 0

    @property
    def user_key(self) -> str:
        return self.identity.rsplit(":", 1)[0]

    @classmethod
    def from_checkpoint(cls, checkpoint: dict[str, object]) -> _DeliveredTurn | None:
        value = checkpoint.get("unnumbered_tail")
        if not isinstance(value, dict):
            return None
        identity, position, minute = value.get("identity"), value.get("position"), value.get("minute")
        if isinstance(identity, str) and type(position) is int and position > 0 and type(minute) is int:
            submitted_ns = value.get("submitted_ns")
            return cls(identity, position, minute, submitted_ns if type(submitted_ns) is int else 0)
        return None

    def checkpoint(self) -> dict[str, object]:
        value: dict[str, object] = {"identity": self.identity, "position": self.position, "minute": self.minute}
        if self.submitted_ns:
            value["submitted_ns"] = self.submitted_ns
        return value


def _delivered_turn(
    checkpoint: dict[str, object], turns: list[Turn], handled: set[str], verified_offset: int
) -> _DeliveredTurn | None:
    saved = _DeliveredTurn.from_checkpoint(checkpoint)
    if saved is not None:
        return saved
    # Fill in the boundary when upgrading an existing verified checkpoint.
    for position in range(len(turns), 0, -1):
        turn = turns[position - 1]
        if (
            turn.end <= verified_offset
            and turn.key in handled
            and turn.prompt_minute is not None
            and turn.is_ready(requires_end=True)
        ):
            return _DeliveredTurn(turn.identity, position, turn.prompt_minute)
    return None


@dataclass(frozen=True)
class _WaitingTurn:
    turn: Turn
    receipt: str | None
    needs_reply: bool
    submitted_ns: int


@dataclass
class _SubmissionRead:
    edits: dict[Turn, int] = field(default_factory=dict)
    resubmitted: set[str] = field(default_factory=set)
    visible_before: set[str] = field(default_factory=set)
    waiting: list[_WaitingTurn] = field(default_factory=list)
    receipts: set[str] = field(default_factory=set)
    retired: set[str] = field(default_factory=set)

    def confirm(self, turn: Turn, submission: Submission, checkpoint: dict[str, object]) -> None:
        ident = submission.path.stem
        if submission.submitted_ns >= self.edits.get(turn, 0):
            # A late reply can change the visible tail without changing
            # the last delivered prompt. Match the pre-submit snapshot
            # against the visible tail, but never replay a delayed stop.
            last_user = checkpoint.get("last_delivered_user")
            visible = checkpoint.get("plain_tail", last_user)
            if (
                submission.submitted_ns > 0
                and isinstance(visible, str)
                and last_user != turn.user_key
                and visible in (submission.observed_users or ())
            ):
                self.resubmitted.add(turn.key)
            self.edits[turn] = submission.submitted_ns
        self.visible_before.update(submission.observed_users or ())
        self.receipts.add(ident)

    def match_untracked_replies(
        self, turns: list[Turn], stops: dict[str, tuple[str | None, str | None]], handled: set[str]
    ) -> None:
        """A stop without a prompt cannot certify the last text in a streaming export."""
        if not stops:
            return
        requires_end = uses_end_markers(turns)
        tracked = set(self.edits) | {item.turn for item in self.waiting}
        candidates = [
            turn
            for turn in turns
            if turn not in tracked
            and turn.key not in handled
            and turn.identity not in self.retired
            and turn.end_status is None
        ]
        for ident, (prompt, digest) in list(stops.items()):
            if digest is None or requires_end:
                continue
            matches = [
                turn for turn in candidates if turn.reply_digest == digest and (prompt is None or turn.prompt == prompt)
            ]
            if len(matches) == 1:
                self.receipts.add(ident)
                del stops[ident]
                self.edits[matches[0]] = 0
                candidates.remove(matches[0])
        if stops:
            receipt = next(iter(stops)) if len(stops) == len(candidates) == 1 else None
            self.waiting.extend(_WaitingTurn(turn, receipt, True, 0) for turn in candidates)


def _is_older_submission(
    submission: Submission,
    turn: Turn,
    checkpoint: dict[str, object],
    tail: _DeliveredTurn | None,
) -> bool:
    if 0 < submission.submitted_ns < _checkpoint_int(checkpoint, "submitted_through", 0):
        return True
    if tail is not None and turn.prompt_minute is not None and submission.submitted_ns > 0:
        submitted_minute = submission.submitted_ns // NS_PER_MINUTE
        if submitted_minute < tail.minute:
            return True
        # The log only has minute precision. If both turns landed in that
        # minute, compare what was visible with the committed prompt identity.
        # The current export may no longer contain that prompt.
        if (
            submitted_minute == tail.minute
            and not 0 < tail.submitted_ns < submission.submitted_ns
            and submission.observed_users is not None
            and tail.user_key not in submission.observed_users
        ):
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


def _follows_delivered_turn(submission: Submission, tail: _DeliveredTurn) -> bool:
    minute = submission.submitted_ns // NS_PER_MINUTE
    if minute != tail.minute:
        return minute > tail.minute
    if tail.submitted_ns:
        return submission.submitted_ns > tail.submitted_ns
    return submission.observed_users is not None and tail.user_key in submission.observed_users


def _unhooked_suffix(
    turns: list[Turn],
    checkpoint: dict[str, object],
    start: int,
    handled: set[str],
    excluded: set[str],
    deferred: set[str],
    tail: _DeliveredTurn | None,
    confirmed: Turn | None,
    *,
    allow_plain: bool,
) -> list[Turn]:
    previous_number = _checkpoint_int(checkpoint, "numbered_through", -1)
    anchor = max(
        (turn.end for turn in turns if turn.user_key == checkpoint.get("last_delivered_user") and turn.key in handled),
        default=-1,
    )
    rewrite_minute = next((turn.prompt_minute for turn in turns if turn.key not in handled), None)
    if allow_plain and anchor < 0 and tail is None and previous_number < 0:
        return [t for t in _plain_replacements(turns, checkpoint, handled) if t.identity not in excluded]
    deferred_minutes = {turn.prompt_minute for turn in turns if turn.user_key in deferred}
    return [
        turn
        for position, turn in enumerate(turns, start=1)
        if turn.start < start
        and turn.key not in handled
        and turn.identity not in excluded
        and (
            (previous_number >= 0 and turn.number is not None and turn.number > previous_number)
            or (turn.number is None and anchor >= 0 and turn.start >= anchor)
            or (
                confirmed is not None
                and turn.prompt_minute is not None
                and turn.prompt_minute == confirmed.prompt_minute
                and turn.start >= confirmed.end
            )
            # An edit may replace the anchor and truncate the old branch.
            # A later timestamp then identifies appends even at reused slots.
            or (
                anchor < 0
                and tail is not None
                and turn.prompt_minute is not None
                and turn.prompt_minute >= tail.minute
                and (
                    (position > tail.position and turn.prompt_minute not in deferred_minutes)
                    or (rewrite_minute is not None and turn.prompt_minute > max(tail.minute, rewrite_minute))
                )
            )
        )
    ]


def _update_pending_plain(
    cursor: dict[str, object],
    checkpoint: dict[str, object],
    turns: list[Turn],
    ordered: list[Turn],
    retired: set[str],
) -> None:
    # A rewrite may hide an incomplete prompt before its late reply arrives.
    plain = _checkpoint_set(checkpoint, "pending_plain")
    if ordered and plain:
        visible = {turn.identity for turn in turns}
        retired.update(plain - visible)
        plain.intersection_update(visible)
        plain.difference_update(turn.identity for turn in ordered)
    if plain - retired:
        cursor["pending_plain"] = sorted(plain - retired)


def _waiting_export(
    records: list[str], candidates: list[Turn], pending: dict[str, object], *, existing: bool
) -> TranscriptRead:
    plain = _checkpoint_set(pending, "pending_plain")
    plain.update(
        turn.identity
        for turn in candidates
        if turn.prompt_minute is None and not turn.numbered and turn.end_status is None
    )
    if plain:
        pending["pending_plain"] = sorted(plain)
    return TranscriptRead(records, len(records), pending, checkpoint_only=existing, retry_later=True)


def _plain_replacements(turns: list[Turn], checkpoint: dict[str, object], handled: set[str]) -> list[Turn]:
    """Recover an edited suffix of a plain export with a successful end marker.

    Do not infer a resubmission from a changed answer or replay a previous
    prompt. Receipts, numbered and timestamped exports have their own order.
    """
    seen = _checkpoint_set(checkpoint, "plain_prompts")
    last = checkpoint.get("last_delivered_user")
    if not seen or not last:
        return []
    if any(turn.numbered or turn.prompt_minute is not None or turn.user_key == last for turn in turns):
        return []
    boundary = max((i for i, turn in enumerate(turns, 1) if turn.key in handled), default=0)
    # Keep incomplete candidates pending; advancing over the partial text
    # would leave just the assistant's last line for the next scan.
    return [turn for turn in turns[boundary:] if turn.prompt not in seen and turn.end_status in {None, "success"}]


def _deferred_rewrite_users(
    checkpoint: dict[str, object],
    turns: list[Turn],
    unanchored: _DeliveredTurn | None,
    handled: set[str],
    retired: set[str],
    submissions: _SubmissionRead,
    confirmed: Turn | None,
) -> set[str]:
    deferred = _checkpoint_set(checkpoint, "deferred_rewrite_users")
    if unanchored is None:
        return deferred
    classified = (
        handled | {turn.key for turn in submissions.edits} | {turn.key for turn in turns if turn.identity in retired}
    )
    if confirmed is not None:
        # A prompt that was already visible at submit time is not part of
        # the confirmed turn's append, even if it moved behind that turn.
        deferred.update(
            turn.user_key
            for turn in turns
            if turn.prompt_minute == confirmed.prompt_minute
            and turn.key not in classified
            and turn.user_key in submissions.visible_before
        )
    # After a rewrite removed the last confirmed turn, the first changed
    # slot may be an edit. With minute timestamps, another changed slot in
    # that same minute can be a new append or part of the old branch.
    # Keep those prompts separate from any later confirmed work, even if
    # Cursor copies them to a different position on the next write.
    replaced_slots = [turn for turn in turns[: unanchored.position] if turn.key not in handled]
    if not replaced_slots:
        return deferred
    first = replaced_slots[0]
    minute = first.prompt_minute
    boundary = confirmed if confirmed is not None and confirmed.prompt_minute == minute else None
    if (
        minute is not None
        and minute >= unanchored.minute
        and (
            boundary is not None
            or any(turn.prompt_minute == minute and turn.key not in classified for turn in replaced_slots[1:])
            or any(turn.prompt_minute == minute and turn.start > first.start for turn in submissions.edits)
        )
    ):
        # A confirmed replacement gives the rewritten branch a new boundary.
        # A same-minute prompt can follow it unless it was already visible
        # before submission or is a prompt we had previously deferred.
        deferred.update(
            turn.user_key
            for turn in turns
            if turn.prompt_minute == minute
            and turn.key not in classified
            and (boundary is None or turn.start < boundary.end)
        )
    return deferred


def _excluded_export_turns(turns: list[Turn], retired: set[str], edits: list[Turn], deferred: set[str]) -> set[str]:
    confirmed = {turn.identity for turn in edits}
    return _excluded_turns(turns, retired, edits) | {
        turn.identity for turn in turns if turn.user_key in deferred and turn.identity not in confirmed
    }


def _save_turn_order(
    cursor: dict[str, object],
    checkpoint: dict[str, object],
    turns: list[Turn],
    ordered: list[Turn],
    excluded: set[str],
    submissions: _SubmissionRead,
    tail: _DeliveredTurn | None,
) -> None:
    numbered = _checkpoint_int(checkpoint, "numbered_through", -1)
    delivered = tail
    plain = _checkpoint_set(checkpoint, "plain_prompts")
    positions = {turn: position for position, turn in enumerate(turns, start=1)}
    for turn in ordered:
        if not turn.is_ready(requires_end=True):
            continue
        position = positions[turn]
        if turn.number is not None:
            numbered = max(numbered, turn.number)
        elif turn.prompt_minute is None:
            plain.add(turn.prompt)
        stamp = submissions.edits.get(turn, 0)
        if turn.prompt_minute is not None and (
            tail is None
            or (turn.prompt_minute, position) >= (tail.minute, tail.position)
            # A confirmed edit can truncate a branch and reuse an earlier slot.
            or (
                turn.prompt_minute == tail.minute
                and (0 < tail.submitted_ns < stamp or (tail == delivered and stamp // NS_PER_MINUTE >= tail.minute))
            )
        ):
            tail = _DeliveredTurn(turn.identity, position, turn.prompt_minute, stamp)
    if tail is not None:
        cursor["unnumbered_tail"] = tail.checkpoint()
    if numbered >= 0:
        cursor["numbered_through"] = numbered
    if plain:
        cursor["plain_prompts"] = sorted(plain)
        cursor["plain_tail"] = turns[-1].user_key if turns else None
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
    retired_replies = {turn.key.rsplit(":", 1)[0] for turn in turns if turn.identity in retired and turn.answered}
    # Numbered prompts identify a recorded generation. For unnumbered
    # prompts, only exclude exact copies of retired replies.
    return (retired - confirmed) | {
        turn.identity
        for turn in turns
        if turn.identity not in confirmed
        and ((turn.numbered and turn.user_key in retired_records) or turn.key.rsplit(":", 1)[0] in retired_replies)
    }


def _partition_incomplete_turns(
    turns: list[Turn],
    submissions: _SubmissionRead,
    recovered: list[Turn],
    waiting: list[_WaitingTurn],
    handled: set[str],
    retired: set[str],
    excluded: set[str],
    start: int,
) -> tuple[set[str], int | None]:
    """Retire superseded replies and leave an unfinished suffix for the next scan."""
    confirmed = {turn.start for turn in [*submissions.edits, *recovered]}
    newest = max(
        (
            turn.start
            for turn in turns
            if turn.identity not in excluded
            and turn.key not in handled
            and (turn.is_ready(requires_end=True) or turn.start in confirmed)
            and (turn.start >= start or turn.start in confirmed)
        ),
        default=-1,
    )
    latest_submission = max(submissions.edits.values(), default=0)
    # Untracked prompts do not appear in waiting. Retire earlier prompts
    # skipped by this rewrite, but leave ordinary completed appends alone.
    tracked = confirmed | {item.turn.start for item in waiting}
    retired.update(
        turn.identity
        for turn in turns
        if turn.start < newest
        and turn.start not in tracked
        and (turn.end_status is None or turn.start < start)
        and turn.prompt_minute is None
        and not turn.numbered
        and turn.key not in handled
    )
    incomplete = set()
    pending_start = None
    for item in waiting:
        turn = item.turn
        if turn.end_status is not None or newest < 0:
            continue
        # The order of records can reflect reply arrival instead of prompt
        # submission. Never retire a later submission on position alone.
        if turn.start < newest and 0 < latest_submission < item.submitted_ns:
            incomplete.add(turn.identity)
        elif turn.start < newest or 0 < item.submitted_ns < latest_submission:
            retired.add(turn.identity)
            if item.receipt is not None:
                submissions.receipts.add(item.receipt)
        elif turn.start > newest and (pending_start is None or turn.start < pending_start):
            pending_start = turn.start
    return incomplete, pending_start


def _must_wait_for_turn(
    waiting: list[_WaitingTurn], excluded: set[str], handled: set[str], continued_turn: Turn | None, start: int
) -> bool:
    return any(
        item.turn.identity not in excluded
        and (
            item.needs_reply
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


def _submission_order(turns: list[Turn], submissions: dict[Turn, int]) -> list[Turn]:
    exact = [submissions[turn] for turn in turns if submissions.get(turn, 0) > 0]
    if exact == sorted(exact):
        return turns

    # A late older reply must not lower the order already established by a
    # newer submission in the same minute before an unhooked follow-up.
    stamps: dict[Turn, int] = {}
    latest_by_minute: dict[int, int] = {}
    previous = 0
    for turn in turns:
        submitted = submissions.get(turn, 0)
        minute = turn.prompt_minute
        if submitted > 0:
            minute = minute if minute is not None else submitted // NS_PER_MINUTE
            latest_by_minute[minute] = max(latest_by_minute.get(minute, 0), submitted)
            previous = submitted
        elif minute is not None:
            previous = latest_by_minute.get(minute, minute * NS_PER_MINUTE)
        stamps[turn] = previous
    return sorted(turns, key=stamps.__getitem__)


def _stage_export_records(
    records: list[str],
    start: int,
    raw: list[Turn],
    ordered: list[Turn],
    selected: set[Turn],
    skipped: set[int],
) -> list[str]:
    staged: list[str] = []
    offset = start
    for slot, turn in zip(raw, ordered, strict=True):
        staged.extend(records[index] for index in range(offset, slot.start) if index not in skipped)
        begin = turn.start if turn in selected else max(start, turn.start)
        staged.extend(records[index] for index in range(begin, turn.end) if index not in skipped)
        offset = max(offset, slot.end)
    staged.extend(records[index] for index in range(offset, len(records)) if index not in skipped)
    return staged


def _export_checkpoint_end(
    num_records: int, start: int, turns: list[Turn], candidates: list[Turn], selected: set[Turn], excluded: set[str]
) -> int:
    latest_selected_end = max((turn.end for turn in selected), default=0)
    pending = candidates
    if uses_end_markers(turns):
        last = next((turn for turn in reversed(turns) if turn.identity not in excluded), None)
        if last is not None and last.start >= start:
            pending = [*pending, last]
    # A still-streaming append can remain visible after the earlier turns
    # have committed. Keep its whole prompt and reply behind the checkpoint.
    return min(
        (
            turn.start
            for turn in pending
            if turn.start >= latest_selected_end
            and turn.end_status is None
            and (turn.numbered or turn.prompt_minute is not None)
        ),
        default=num_records,
    )


def _successful_exports(turns: list[OrderedTurn], exported: list[Turn]) -> dict[str, int]:
    """A JSONL marker has no generation ID. Require a unique exchange on both sides."""
    pairs = [(prompt_digest(turn.prompt), turn.saved_reply_digest) for turn in turns]
    native_counts = Counter(pairs)
    export_counts = Counter((row.prompt, row.reply_digest) for row in exported)
    confirmed: dict[tuple[str, str | None], int] = {
        (row.prompt, row.reply_digest): row.start
        for row in exported
        if row.end_status == "success" and row.reply_digest is not None
    }
    return {
        turn.generation: confirmed[pair]
        for turn, pair in zip(turns, pairs, strict=True)
        if pair in confirmed and native_counts[pair] == export_counts[pair] == 1
    }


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
        daemon_root: Path | None = None,
    ) -> None:
        target = Path(os.path.expanduser(str(session_dir)))
        self._composer_paths: dict[Path, str] = {}
        self._native_paths: dict[str, Path] = {}
        self._unsupported_native_sessions: set[str] = set()
        self._native_aliases: dict[str, Path] = {}
        self._native_roots = (
            (daemon_root,)
            if daemon_root is not None
            else tuple(Path.home() / root / "agent-host-daemon" for root in (".cursor", ".grok"))
            if target == Path(os.path.expanduser(SESSION_DIR))
            and composer_db is None
            and not (os.environ.get("CURSOR_STATE_DB") or os.environ.get("CURSOR_USER_DATA_DIR"))
            else ()
        )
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

    def native_session_path(self, session_id: str) -> Path | None:
        if Path(session_id).name != session_id or session_id in {"", ".."}:
            return None
        paths = (root / "sessions" / session_id / "session.sqlite" for root in self._native_roots)
        return next((path for path in paths if path.is_file() and supports_native_order(path) is True), None)

    def exists(self) -> bool:
        return (
            any((root / "sessions").is_dir() for root in self._native_roots)
            or (self._jsonl_enabled and self._root.is_dir())
            or (self._composer_db is not None and self._composer_db.is_file())
        )

    def scan_region(self, path: Path) -> str:
        if self._is_native(path):
            return f"native:{path.parent.name}"
        if self._needs_receipts(path):
            # A receipt can arrive without changing transcript mtime. A quiet
            # session must not stop scanning the other receipt-bearing chats.
            return f"receipt:{self.key(path)}"
        return "composer" if path in self._composer_paths else "agent-transcripts"

    def _needs_receipts(self, path: Path) -> bool:
        return prompt_digest(self.session_id(path)) in self._receipt_sessions

    def _is_native(self, path: Path) -> bool:
        return self._native_paths.get(path.parent.name) == path

    def key(self, path: Path) -> str:
        if self._is_native(path):
            return f"native/{path.parent.name}"
        composer_id = self._composer_paths.get(path)
        if composer_id is not None:
            return f"composer/{composer_id}"
        return super().key(path)

    def previous_cursor(self, path: Path, manifest: dict[str, dict[str, object]]) -> dict[str, object] | None:
        session_id = self.session_id(path)
        current = manifest.get(self.key(path))
        if current is not None and "window_base" in current:
            return current
        native = manifest.get(f"native/{session_id}")
        legacy = self._legacy_cursor(path, manifest)
        if native is None:
            return legacy
        if (
            legacy is not None
            and legacy.get("fallback_from_native") == _native_checkpoint_token(native)
            and (self._is_native(path) or session_id in self._unsupported_native_sessions)
        ):
            return legacy
        return native

    def _legacy_cursor(self, path: Path, manifest: dict[str, dict[str, object]]) -> dict[str, object] | None:
        if self._is_native(path):
            alias = self._native_aliases.get(path.parent.name)
            if alias is not None and super().key(alias) in manifest:
                return manifest[super().key(alias)]
            return manifest.get(f"composer/{path.parent.name}")
        return super().previous_cursor(path, manifest)

    def session_id(self, path: Path) -> str:
        if self._is_native(path):
            return path.parent.name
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
        composer_entries = self._discover_composers()
        legacy_ids = {path.stem for _, path in entries}
        legacy_ids.update(self._composer_paths.values())
        native = self._discover_native(legacy_ids)
        self._native_paths = {session_id: path for session_id, (_, path) in native.items()}
        self._native_aliases = {path.stem: path for _, path in entries if path.stem in native}
        entries.extend(composer_entries)
        entries = [(stamp, path) for stamp, path in entries if self.session_id(path) not in native]
        entries.extend(native.values())
        self._receipt_sessions = receipt_sessions(self._submissions_base) if self._submissions_base else set()
        entries.sort(key=lambda item: item[0], reverse=True)
        return [path for _, path in entries]

    def _discover_native(self, legacy_ids: set[str]) -> dict[str, tuple[float, Path]]:
        native: dict[str, tuple[float, Path]] = {}
        self._unsupported_native_sessions.clear()
        for root in self._native_roots:
            for path in (root / "sessions").glob("*/session.sqlite"):
                try:
                    stamp = path.stat().st_mtime
                except FileNotFoundError:
                    continue
                with contextlib.suppress(FileNotFoundError):
                    stamp = max(stamp, path.with_name("session.sqlite-wal").stat().st_mtime)
                session_id = path.parent.name
                if session_id in legacy_ids:
                    support = supports_native_order(path)
                    if support is False:
                        self._unsupported_native_sessions.add(session_id)
                    if support is not True:
                        continue
                previous = native.get(session_id)
                if previous is None or stamp > previous[0]:
                    native[session_id] = (stamp, path)
        return native

    def saved_replies(self, session_id: str) -> dict[str, tuple[str, str]]:
        """Use a second, generation-specific record to verify markerless exports."""
        if Path(session_id).name != session_id or session_id in {"", ".."}:
            return {}
        try:
            for root in self._native_roots:
                path = root / "sessions" / session_id / "session.sqlite"
                if path.is_file():
                    return saved_replies(path)
            if self._composer_db is not None and self._composer_db.is_file():
                return self._composer_reply(self._composer_db, session_id)
        except (TranscriptReadError, ValueError) as exc:
            logger.debug("Cursor reply not yet available for %s: %s", session_id, exc)
        return {}

    def _composer_reply(self, db: Path, session_id: str) -> dict[str, tuple[str, str]]:
        # Read the status and bubbles from one SQLite snapshot. A cancelled
        # bubble can also have text and a completedAtMs timestamp.
        key = _COMPOSER_PREFIX + session_id
        prefix = f"{_BUBBLE_PREFIX}{session_id}:"
        rows = self._query(
            db,
            "SELECT key, value FROM cursorDiskKV WHERE key = ? OR (key >= ? AND key < ?)",
            key,
            prefix,
            prefix[:-1] + ";",
        )
        items = {name: json.loads(raw) for name, raw in rows if isinstance(raw, str)}
        composer = items.get(key)
        if not isinstance(composer, dict) or composer.get("status") != "completed":
            return {}
        generation = composer.get("latestChatGenerationUUID")
        if not isinstance(generation, str) or not generation:
            return {}
        prompts = [
            (name, item.get("text"))
            for name, item in items.items()
            if name.startswith(prefix)
            and isinstance(item, dict)
            and item.get("type") == 1
            and item.get("requestId") == generation
        ]
        if len(prompts) != 1:
            return {}
        user, prompt = prompts[0]
        steps = {
            int(index): item
            for name, item in items.items()
            if name.startswith(user + "/s:") and (index := name.removeprefix(user + "/s:")).isdigit()
        }
        if not steps or len(steps) != max(steps) + 1 or not isinstance(prompt, str):
            return {}
        last = steps[max(steps)]
        if not isinstance(last, dict) or last.get("type") != 2 or last.get("toolFormerData"):
            return {}
        text = last.get("text")
        if not isinstance(text, str) or not text.strip():
            return {}
        return {prompt_digest(generation): (prompt_digest(prompt), prompt_digest(text))}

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

    def submission_snapshot(self, session_id: str, transcript: object) -> tuple[list[Turn], bool, int] | None:
        """Read the turns visible to the hook in the corresponding transcript."""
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
        return turns, uses_end_markers(turns), number

    def _content_records(self, records: list[str]) -> list[tuple[int, str]]:
        return [(index, row) for index, row in enumerate(records) if self.classify(row) is not RecordKind.OTHER]

    def _native_boundary(self, path: Path, turns: list[OrderedTurn], previous: dict[str, object]) -> int | None:
        """Find the first unread native turn, even if an edit replaced the old export."""
        alias = self._native_aliases.get(path.parent.name)
        raw = super().read_records(alias) if alias is not None else self._read_composer_records(path.parent.name)
        content = self._content_records(raw)
        offset, _, verified, legacy = _resume_offset(content, len(raw), previous)
        handled = _checkpoint_set(previous, "handled_turns")
        exported = transcript_turns(content, raw)
        native = [_exchange_fingerprint(prompt_digest(turn.prompt), records_for_turn(turn)) for turn in turns]
        committed = [
            _exchange_fingerprint(turn.prompt, raw[turn.start : turn.end])
            for turn in exported
            if turn.key in handled or (verified and turn.end <= offset)
        ]
        if committed and committed[-1] is not None and native.count(committed[-1]) == 1:
            return native.index(committed[-1]) + 1

        # A rewrite can erase the old anchor, or replace the entire prefix
        # covered by a legacy line count. Prefer a new generation's receipt.
        acknowledged = _checkpoint_set(previous, "acknowledged_submissions")
        known = set(committed)
        appended = _successful_exports(turns, exported) if legacy or verified else {}
        for index, turn in enumerate(turns):
            if prompt_digest(turn.generation) in acknowledged or native[index] in known:
                continue
            if appended.get(turn.generation, -1) >= offset:
                return index
            if self._submissions_base is not None and has_submission(
                self._submissions_base, path.parent.name, turn.generation
            ):
                return index
        # A scan can race both hooks. Preserve the old checkpoint until
        # the delivered prefix or a fresh submission can be identified.
        return None

    def _native_successes(self, session_id: str, turns: list[OrderedTurn]) -> dict[str, int]:
        alias = self._native_aliases.get(session_id)
        if alias is None:
            return {}
        try:
            raw = super().read_records(alias)
            return _successful_exports(turns, transcript_turns(self._content_records(raw), raw))
        except (TranscriptReadError, ValueError) as exc:
            logger.warning("could not verify Cursor export %s: %s", alias, exc)
            return {}

    def _ready_native_reply(
        self, session_id: str, turn: OrderedTurn, successes: dict[str, int]
    ) -> tuple[list[str], bool]:
        status, digest = (
            native_completion(self._submissions_base, session_id, turn.generation)
            if self._submissions_base is not None
            else (None, None)
        )
        if status in {"aborted", "error"}:
            return [], True
        if status is None and digest is None and turn.generation in successes:
            status = "completed"
        if native_reply_complete(turn, status, digest):
            return records_for_turn(turn), True
        return [], False

    def _native_batches(
        self, session_id: str, turns: list[OrderedTurn], seen: set[str], ignored: set[str], boundary: int
    ) -> tuple[list[tuple[OrderedTurn, list[str]]], bool]:
        anchor = max(
            (index for index, turn in enumerate(turns) if turn.submitted_ms == boundary and turn.generation in seen),
            default=len(turns),
        )
        batches: list[tuple[OrderedTurn, list[str]]] = []
        successes = None
        retry_later = False
        for index, turn in enumerate(turns):
            if turn.submitted_ms < boundary:
                seen.add(turn.generation)
            if (
                turn.generation in seen
                or turn.generation in ignored
                or (turn.submitted_ms == boundary and index <= anchor)
            ):
                continue
            if successes is None:
                successes = self._native_successes(session_id, turns)
            batch, settled = self._ready_native_reply(session_id, turn, successes)
            if not settled:
                retry_later = True
                continue
            if batch:
                seen.add(turn.generation)
                batches.append((turn, batch))
            else:
                # A cancelled turn must not move the tie-break boundary for
                # a still-pending turn with the same submission timestamp.
                ignored.add(turn.generation)
        return batches, retry_later

    def _read_native(self, path: Path, previous: dict[str, object] | None) -> TranscriptRead:
        turns = sorted(read_ordered_turns(path), key=lambda turn: turn.submitted_ms)
        checkpoint = previous or {}
        seen = _checkpoint_set(checkpoint, "native_seen")
        ignored = _checkpoint_set(checkpoint, "native_ignored")
        if self._submissions_base is not None and (seen or ignored):
            discard_delivered_receipts(self._submissions_base, path.parent.name, seen | ignored)
        latest = _checkpoint_int(checkpoint, "native_through_ms", 0)
        export_anchor = checkpoint.get("native_export_anchor")
        if "native_through_ms" not in checkpoint and _checkpoint_int(checkpoint, "lines", 0):
            migration = self._native_boundary(path, turns, checkpoint)
            if migration is None:
                return TranscriptRead([], 0, checkpoint, retry_later=True)
            if migration:
                last_read = turns[migration - 1]
                latest = last_read.submitted_ms
                export_anchor = _exchange_fingerprint(prompt_digest(last_read.prompt), records_for_turn(last_read))
                seen.update(turn.generation for turn in turns[:migration])

        batches, retry_later = self._native_batches(path.parent.name, turns, seen, ignored, latest)
        records = [record for _, batch in batches for record in batch]
        if batches:
            last, batch = batches[-1]
            latest = last.submitted_ms
            export_anchor = _exchange_fingerprint(prompt_digest(last.prompt), batch)
        cursor: dict[str, object] = {"native_through_ms": latest, "native_seen": sorted(seen)}
        if ignored:
            cursor["native_ignored"] = sorted(ignored)
        if export_anchor is not None:
            cursor["native_export_anchor"] = export_anchor
        return TranscriptRead(
            records,
            0,
            cursor,
            checkpoint_only=not records and any(checkpoint.get(k) != v for k, v in cursor.items()),
            retry_later=retry_later,
        )

    def read_incremental(self, path: Path, previous: dict[str, object] | None) -> TranscriptRead:
        """Resume a verified prefix and submit identifiable edits once."""
        # A Cursor checkpoint describes all selected edits, even if only the first
        # window was committed. Rebuild that selection from its original baseline.
        partial = previous if previous is not None and "window_base" in previous else None
        baseline = partial["window_base"] if partial is not None else previous
        if not isinstance(baseline, dict):
            baseline = None
        read = self._read_selection(path, baseline)
        if not read.changed:
            if partial is not None and read.retry_later:
                return TranscriptRead([], 0, partial, retry_later=True)
            return read

        # Verify the prefix before skipping it. A rewrite can keep the same length.
        digest = hashlib.sha256()
        records, begin = read.records, read.start
        through = begin

        def prefix(end: int) -> str:
            nonlocal digest, through
            if end < through:
                digest = hashlib.sha256()
                through = begin
            for record in records[through:end]:
                digest.update(record.encode("utf-8"))
                digest.update(b"\n")
            through = end
            return digest.hexdigest()

        if partial is not None:
            end = _checkpoint_int(partial, "lines", 0)
            if begin < end <= len(records) and prefix(end) == partial.get("window_prefix"):
                read = replace(read, start=end)

        generation = hashlib.sha256(json.dumps(read.cursor, sort_keys=True).encode()).hexdigest()

        def partial_cursor(end: int) -> dict[str, object]:
            return {"window_base": baseline, "window_prefix": prefix(end), "generation": generation}

        return replace(read, cursor={**read.cursor, "generation": generation}, partial_cursor=partial_cursor)

    def _read_selection(self, path: Path, previous: dict[str, object] | None) -> TranscriptRead:
        if self._is_native(path):
            return self._read_native(path, previous)
        if previous is not None and "native_through_ms" in previous:
            if self.session_id(path) not in self._unsupported_native_sessions:
                # A missing native store can leave a stale JSONL copy behind.
                return TranscriptRead([], 0, previous, retry_later=True)
            return self._resume_legacy_export(path, previous)
        return self._read_export(path, previous, self.read_records(path))

    def _resume_legacy_export(self, path: Path, native: dict[str, object]) -> TranscriptRead:
        """Resume only after the exact turn already committed by the native reader."""
        records = self.read_records(path)
        anchor = native.get("native_export_anchor")
        matches = [
            turn.end
            for turn in transcript_turns(self._content_records(records), records)
            if anchor is not None and _exchange_fingerprint(turn.prompt, records[turn.start : turn.end]) == anchor
        ]
        if len(matches) != 1:
            return TranscriptRead([], 0, native, retry_later=True)
        delivered = _checkpoint_set(native, "native_seen") | _checkpoint_set(native, "native_ignored")
        previous: dict[str, object] = {
            "lines": matches[0],
            "fallback_from_native": _native_checkpoint_token(native),
            "acknowledged_submissions": sorted(prompt_digest(generation) for generation in delivered),
        }
        read = self._read_export(path, previous, records)
        if not read.changed:
            return TranscriptRead([], 0, native, retry_later=True)
        return read

    def _read_export(self, path: Path, previous: dict[str, object] | None, records: list[str]) -> TranscriptRead:
        content = self._content_records(records)
        checkpoint = previous or {}
        start, content_digest, prefix_verified, legacy_boundary = _resume_offset(content, len(records), previous)
        turns = transcript_turns(content, records)
        handled = _checkpoint_set(checkpoint, "handled_turns")
        tail = _delivered_turn(checkpoint, turns, handled, start if prefix_verified else 0)
        anchor = next((turn for turn in turns if turn.identity == tail.identity), None) if tail is not None else None
        submissions = self._submission_turns(path, turns, content, checkpoint, tail)
        handled.difference_update(submissions.resubmitted)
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
        if tail is not None:
            retired.update(
                turn.identity
                for turn in turns
                if turn.prompt_minute is not None
                and (
                    turn.prompt_minute < tail.minute
                    or (turn.prompt_minute == tail.minute and anchor is not None and turn.start < anchor.start)
                )
                and turn.key not in handled
                and turn.key not in potential_edits
            )
        unanchored = tail if anchor is None and not prefix_verified else None
        confirmed = max(
            (turn for turn, stamp in submissions.edits.items() if unanchored is not None and stamp > 0),
            key=submissions.edits.__getitem__,
            default=None,
        )
        deferred = _deferred_rewrite_users(checkpoint, turns, unanchored, handled, retired, submissions, confirmed)
        deferred_cursor = {"deferred_rewrite_users": sorted(deferred)} if deferred else {}
        excluded = _excluded_export_turns(turns, retired, edits, deferred)
        candidates = _unhooked_suffix(
            turns,
            checkpoint,
            start,
            handled,
            excluded,
            deferred,
            tail,
            confirmed,
            allow_plain=not potential_edits and not legacy_boundary and start == len(records),
        )
        has_end_markers = uses_end_markers(turns)
        awaiting_reply = {item.turn for item in waiting if item.turn.end_status is None}
        recovered = [
            turn
            for turn in candidates
            if turn not in awaiting_reply and turn.is_ready(has_end_markers or turn.prompt_minute is None)
        ]
        # A confirmed resubmission can reuse an earlier prompt's row in place.
        waiting = [
            item
            for item in waiting
            if item.turn not in recovered
            and item.turn.identity not in excluded
            and not 0 < item.submitted_ns < submissions.edits.get(item.turn, 0)
        ]
        incomplete, pending_start = _partition_incomplete_turns(
            turns, submissions, recovered, waiting, handled, retired, excluded, start
        )
        excluded = _excluded_export_turns(turns, retired, edits, deferred) | incomplete
        waiting_for_suffix = any(turn.end_status is None for turn in candidates) and not recovered and not edits
        # A trailing, still-streaming append must not hold back an already
        # confirmed prefix. Leave its prompt as the next unread record.
        if pending_start is not None:
            waiting = [item for item in waiting if item.turn.start < pending_start]
        # A complete rewrite still waits for its stop. An incomplete reply
        # retires once a newer complete turn can be delivered, so waiting on
        # the older reply cannot block or roll back that newer evidence.
        # A rewrite alone is not a delivered snapshot. Preserve the durable
        # position until a receipt or a recoverable suffix establishes progress.
        if (
            (unanchored is not None and not edits and not recovered)
            or waiting_for_suffix
            or _must_wait_for_turn(waiting, excluded, handled, continued_turn, start)
        ):
            return _waiting_export(
                records, candidates, {**checkpoint, **deferred_cursor}, existing=previous is not None
            )

        selected = {
            turn
            for turn in edits + recovered
            if turn.key not in handled and turn != continued_turn and turn.identity not in excluded
        }
        handled.update(turn.key for turn in edits + recovered)
        checkpoint_end = _export_checkpoint_end(len(records), start, turns, candidates, selected, excluded)
        if pending_start is not None:
            checkpoint_end = min(checkpoint_end, pending_start)
        staged = [
            turn
            for turn in turns
            if turn.identity not in excluded and (start < turn.end <= checkpoint_end or turn in selected)
        ]
        ordered = _submission_order(staged, submissions.edits)
        last_delivered_user = next(
            (turn.user_key for turn in reversed(ordered) if turn.start >= start or turn in selected),
            last_delivered_user,
        )

        # For a verified append, the records before start have already been
        # offered. Track the full turn so a later stop cannot replay it.
        if prefix_verified or legacy_boundary:
            handled.update(turn.key for turn in staged if turn.end > start and turn.answered)

        pending_suffix = checkpoint_end < len(records)
        checkpoint_content = content
        if pending_suffix:
            checkpoint_content = [(index, row) for index, row in content if index < checkpoint_end]
            _, content_digest, _, _ = _resume_offset(checkpoint_content, checkpoint_end, None)

        cursor: dict[str, object] = {
            "lines": checkpoint_end,
            "content_lines": len(checkpoint_content),
            "content_sha256": content_digest,
            "handled_turns": sorted(handled),
            "last_delivered_user": last_delivered_user,
            "acknowledged_submissions": sorted(submissions.receipts),
            **deferred_cursor,
            **{key: checkpoint[key] for key in ("fallback_from_native",) if key in checkpoint},
        }
        _update_pending_plain(cursor, checkpoint, turns, ordered, retired)
        _save_turn_order(cursor, checkpoint, turns, ordered, excluded, submissions, tail)
        # An out-of-order batch may precede a still-streaming correction.
        # A later copy of its older replies must not undo the correction.
        newest = _checkpoint_int(cursor, "submitted_through", 0)
        retired.update(
            turn.identity
            for turn in ordered
            if submissions.edits.get(turn, 0) > 0
            and (incomplete or (ordered is not staged and submissions.edits[turn] < newest))
        )
        if retired:
            cursor["retired_turns"] = sorted(retired)
        skipped = _excluded_records(turns, excluded, len(records))
        if selected or skipped:
            records = _stage_export_records(records[:checkpoint_end], start, staged, ordered, selected, skipped)
            start = 0
        else:
            records = records[:checkpoint_end]
            start = min(start, checkpoint_end)
        return TranscriptRead(
            records=records,
            start=start,
            cursor=cursor,
            checkpoint_only=start == len(records)
            and any(checkpoint.get(key) != value for key, value in cursor.items()),
            retry_later=pending_suffix or bool(incomplete),
        )

    def _submission_turns(
        self,
        path: Path,
        turns: list[Turn],
        content: list[tuple[int, str]],
        checkpoint: dict[str, object],
        tail: _DeliveredTurn | None,
    ) -> _SubmissionRead:
        observed = _SubmissionRead()
        if self._submissions_base is None:
            return observed
        acknowledged = _checkpoint_set(checkpoint, "acknowledged_submissions")
        observed.retired.update(_checkpoint_set(checkpoint, "retired_turns"))
        observed.retired.update(turn.identity for turn in turns if turn.end_status not in {None, "success"})
        deferred = _checkpoint_set(checkpoint, "deferred_rewrite_users")
        observed.receipts.update(acknowledged)
        transcript_has_end_markers = uses_end_markers(turns)
        saved = (
            self.saved_replies(self.session_id(path))
            if not transcript_has_end_markers and self._needs_receipts(path)
            else {}
        )
        for submission in read_submissions(self._submissions_base, self.session_id(path), path, include_failed=True):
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

            candidates = self._turn_candidates(turns, submission, content)
            if len(candidates) != 1:
                continue
            turn = candidates[0]
            requires_end = submission.requires_end or transcript_has_end_markers
            prompt, reply = saved.get(ident, (None, None))
            response = submission.response or (reply if prompt == turn.prompt and completed else None)
            if submission.path.suffix in {".aborted", ".error"} or _is_older_submission(
                submission, turn, checkpoint, tail
            ):
                observed.retired.add(turn.identity)
                observed.receipts.add(ident)
            elif turn.user_key in deferred and tail is not None and not _follows_delivered_turn(submission, tail):
                # A stop confirms completion, but an ambiguous old reply also
                # needs proof that it was submitted after the last delivered turn.
                continue
            elif (completed or response is not None) and turn.matches_completion(requires_end, response):
                observed.confirm(turn, submission, checkpoint)
            elif completed and turn.end_status is not None:
                # A terminal failure must not block later turns in this chat.
                observed.receipts.add(ident)
            else:
                # A live markerless export may still be streaming after stop.
                # Keep it out of both the edited and the raw append paths.
                needs_reply = completed or not requires_end or (turn.answered and turn.end_status is None)
                observed.waiting.append(_WaitingTurn(turn, ident, needs_reply, submission.submitted_ns))
        stops = unmatched_stops(self._submissions_base, self.session_id(path), acknowledged, saved)
        observed.match_untracked_replies(turns, stops, _checkpoint_set(checkpoint, "handled_turns"))
        return observed

    def _turn_candidates(self, turns: list[Turn], submission: Submission, content: list[tuple[int, str]]) -> list[Turn]:
        prior = submission.prior_turns
        if prior is None:
            return []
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

    def project_track(self, clean: str, track: TranscriptTrack) -> str | None:
        return project_message_envelope(clean, track)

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
