"""Match Cursor prompts to completed generations without saving prompt text."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import tempfile
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from memu.hosts.cursor.turns import NS_PER_MINUTE, match_submission_identity, prompt_digest

logger = logging.getLogger(__name__)
_TRANSCRIPT_FLUSH_GRACE_SECONDS = 3.0
_TERMINAL_STATUSES = ("aborted", "error", "completed")


@dataclass(frozen=True)
class Submission:
    path: Path
    prompt: str
    prior_turns: frozenset[str] | None
    turn: str | None
    identity: str | None
    requires_end: bool
    submitted_ns: int
    observed_number: int | None
    observed_users: frozenset[str] | None


def _session_dir(base: Path, session_id: str) -> Path:
    return base / ".cursor-submissions" / prompt_digest(session_id)


def _pending_path(base: Path, event: dict[str, Any]) -> Path | None:
    session_id = event.get("conversation_id")
    generation_id = event.get("generation_id")
    if not isinstance(session_id, str) or not session_id or not isinstance(generation_id, str) or not generation_id:
        return None
    return _session_dir(base, session_id) / f"{prompt_digest(generation_id)}.pending"


def record_prompt(base: Path, event: dict[str, Any], prompt: str) -> None:
    try:
        _record_prompt(base, event, prompt)
    except OSError as exc:
        logger.warning("could not record Cursor submission: %s", exc)


def _record_prompt(base: Path, event: dict[str, Any], prompt: str) -> None:
    from memu.hosts.cursor.sessions import CursorTranscriptSource

    path = _pending_path(base, event)
    if path is None or path.exists() or path.with_suffix(".json").exists():
        return
    prompt_hash = prompt_digest(prompt)
    submitted_ns = time.time_ns()
    source = CursorTranscriptSource()
    snapshot = source.submission_snapshot(event["conversation_id"], event.get("transcript_path"))
    if snapshot is None:
        return
    turns, requires_end, observed_number = snapshot
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_receipt(
        path,
        {
            "prompt_sha256": prompt_hash,
            "prior_turns": [turn.key for turn in turns if turn.prompt == prompt_hash],
            "requires_end": requires_end,
            "submitted_ns": submitted_ns,
            "observed_number": observed_number,
            "observed_users": sorted({
                turn.user_key for turn in turns if turn.prompt_minute == submitted_ns // NS_PER_MINUTE
            }),
            "transcript_path": event.get("transcript_path"),
        },
    )


def _write_receipt(path: Path, receipt: dict[str, Any]) -> None:
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(receipt, file)
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def finish_prompt(base: Path, event: dict[str, Any]) -> Path | None:
    path = _pending_path(base, event)
    if path is None:
        return None
    status = event.get("status")
    if status in _TERMINAL_STATUSES:
        path.parent.mkdir(parents=True, exist_ok=True)
        _write_receipt(path.with_suffix(f".{status}"), {"generation_id": event["generation_id"]})
    if status != "completed":
        path.unlink(missing_ok=True)
        return None
    with contextlib.suppress(FileNotFoundError):
        try:
            receipt = json.loads(path.read_text(encoding="utf-8"))
        except (UnicodeError, json.JSONDecodeError):
            logger.warning("invalid Cursor submission receipt: %s", path)
            return None
        if not isinstance(receipt, dict) or not isinstance(receipt.get("prompt_sha256"), str):
            logger.warning("invalid Cursor submission receipt: %s", path)
            return None
        _bind_completed_turn(event["conversation_id"], receipt)
        receipt["generation_id"] = event["generation_id"]
        completed = path.with_suffix(".json")
        _write_receipt(completed, receipt)
        path.unlink(missing_ok=True)
        return completed
    return None


def record_response(base: Path, event: dict[str, Any]) -> Path | None:
    path = _pending_path(base, event)
    message = event.get("text")
    if path is not None and isinstance(message, str) and message.strip():
        path.parent.mkdir(parents=True, exist_ok=True)
        response = path.with_suffix(".response")
        _write_receipt(response, {"sha256": prompt_digest(message), "generation_id": event["generation_id"]})
        return response
    return None


def completed_receipt(base: Path, event: dict[str, Any]) -> Path | None:
    path = _pending_path(base, event)
    return path.with_suffix(".completed") if path is not None and event.get("status") == "completed" else None


def native_completion(base: Path, session_id: str, generation: str) -> tuple[str | None, str | None]:
    directory = _session_dir(base, session_id)
    key = prompt_digest(generation)
    status = next((status for status in _TERMINAL_STATUSES if (directory / f"{key}.{status}").is_file()), None)
    digest = None
    with contextlib.suppress(OSError, ValueError, AttributeError):
        receipt = json.loads((directory / f"{key}.response").read_text(encoding="utf-8"))
        digest = receipt.get("sha256")
    # Receipts created before terminal status files were introduced were
    # written only after a successful stop.
    if status is None:
        with contextlib.suppress(OSError, ValueError, AttributeError):
            legacy = json.loads((directory / f"{key}.json").read_text(encoding="utf-8"))
            if isinstance(legacy.get("prompt_sha256"), str):
                status = "completed"
    return status, digest if isinstance(digest, str) else None


def _bind_completed_turn(session_id: str, receipt: dict[str, Any]) -> None:
    from memu.hosts.cursor.sessions import CursorTranscriptSource

    prior = receipt.get("prior_turns")
    if not isinstance(prior, list):
        return
    source = CursorTranscriptSource()
    snapshot = source.submission_snapshot(session_id, receipt.get("transcript_path"))
    if snapshot is None:
        return
    turns, has_end_markers, _ = snapshot
    requires_end = receipt.get("requires_end") is True or has_end_markers
    receipt["requires_end"] = requires_end
    identity = receipt.get("identity")
    candidates = [turn for turn in turns if turn.prompt == receipt["prompt_sha256"] and turn.key not in prior]
    if isinstance(identity, str):
        candidates = match_submission_identity(candidates, identity)
    if len(candidates) != 1:
        return
    turn = candidates[0]
    # The prompt is stable while Cursor is still writing the reply. Keep the
    # occurrence it showed at stop, even if its final reply hash isn't ready.
    if turn.numbered:
        receipt["identity"] = turn.identity
    if turn.is_ready(requires_end):
        receipt["turn"] = turn.key


def wait_for_transcript(
    path: Path, session_id: str, *, session_dir: str | None = None, timeout: float = _TRANSCRIPT_FLUSH_GRACE_SECONDS
) -> bool:
    """Wait briefly for the transcript to contain the confirmed reply."""
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(receipt, dict):
        return False
    deadline = time.monotonic() + timeout
    generation = receipt.get("generation_id")
    if isinstance(generation, str) and session_dir is not None:
        from memu.hosts.cursor.sessions import CursorTranscriptSource

        native = CursorTranscriptSource(session_dir).native_session_path(session_id)
        if native is not None:
            return _wait_for_native(native, path, session_id, generation, deadline)
    if not isinstance(receipt.get("prompt_sha256"), str):
        return False
    while "turn" not in receipt and path.is_file():
        _bind_completed_turn(session_id, receipt)
        remaining = deadline - time.monotonic()
        if "turn" in receipt:
            return True
        if remaining <= 0:
            return False
        time.sleep(min(0.05, remaining))
    return "turn" in receipt


def _wait_for_native(native: Path, path: Path, session_id: str, generation: str, deadline: float) -> bool:
    from memu.hosts.base import TranscriptReadError
    from memu.hosts.cursor.ordered import native_reply_complete, read_ordered_turns

    base = path.parents[2]
    while path.is_file():
        status, digest = native_completion(base, session_id, generation)
        if status in {"aborted", "error"}:
            return False
        with contextlib.suppress(TranscriptReadError):
            turns = read_ordered_turns(native)
            if any(turn.generation == generation and native_reply_complete(turn, status, digest) for turn in turns):
                return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(0.05, remaining))
    return False


def discard_delivered_receipts(base: Path, session_id: str, delivered: set[str]) -> None:
    """Remove completed receipts whose generations have a durable native cursor."""
    keys = {prompt_digest(generation) for generation in delivered}
    for path in _session_dir(base, session_id).glob("*"):
        if path.stem in keys and path.suffix in {".json", ".response", ".completed", ".aborted", ".error"}:
            with contextlib.suppress(OSError):
                path.unlink(missing_ok=True)


def receipt_sessions(base: Path) -> set[str]:
    return {path.parent.name for path in (base / ".cursor-submissions").glob("*/*.json")}


def read_submissions(base: Path, session_id: str, transcript: Path) -> Iterator[Submission]:
    """Leave each receipt available until its own turn is handled."""
    for path in _session_dir(base, session_id).glob("*"):
        if path.suffix == ".pending" and path.with_suffix(".json").exists():
            continue
        if path.suffix not in {".pending", ".json"}:
            continue
        try:
            receipt = json.loads(path.read_text(encoding="utf-8"))
            digest = receipt["prompt_sha256"]
            if not isinstance(digest, str):
                continue
            target = receipt.get("transcript_path")
            if isinstance(target, str) and target and Path(target).resolve() != transcript.resolve():
                continue
            prior = receipt.get("prior_turns")
            keys = frozenset(key for key in prior if isinstance(key, str)) if isinstance(prior, list) else None
            turn = receipt.get("turn")
            identity = receipt.get("identity")
            submitted = receipt.get("submitted_ns")
            observed = receipt.get("observed_number")
            users = receipt.get("observed_users")
            yield Submission(
                path=path,
                prompt=digest,
                prior_turns=keys,
                turn=turn if isinstance(turn, str) else None,
                identity=identity if isinstance(identity, str) else None,
                requires_end=receipt.get("requires_end") is True,
                submitted_ns=submitted if isinstance(submitted, int) else 0,
                observed_number=observed if isinstance(observed, int) else None,
                observed_users=frozenset(key for key in users if isinstance(key, str))
                if isinstance(users, list)
                else None,
            )
        except FileNotFoundError:
            # A stop hook may move a pending receipt while this scan is running.
            continue
        except (OSError, ValueError, KeyError, TypeError) as exc:
            logger.warning("could not read Cursor submission receipt %s: %s", path, exc)
