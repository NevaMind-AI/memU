"""Match Cursor prompts to completed generations without saving prompt text."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def prompt_digest(prompt: str) -> str:
    return hashlib.sha256(prompt.strip().encode("utf-8")).hexdigest()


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
    path = _pending_path(base, event)
    if path is None or path.with_suffix(".json").exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(
                {
                    "prompt_sha256": prompt_digest(prompt),
                    "submitted_ns": time.time_ns(),
                    "transcript_path": event.get("transcript_path"),
                },
                file,
            )
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def finish_prompt(base: Path, event: dict[str, Any]) -> None:
    path = _pending_path(base, event)
    if path is None:
        return
    if event.get("status") != "completed":
        path.unlink(missing_ok=True)
        return
    with contextlib.suppress(FileNotFoundError):
        path.replace(path.with_suffix(".json"))


def completed_prompts(base: Path, session_id: str, transcript: Path, *, after: int) -> Iterator[tuple[str, int]]:
    """Yield completed prompts newer than the durable session checkpoint."""
    for path in _session_dir(base, session_id).glob("*.json"):
        try:
            receipt = json.loads(path.read_text(encoding="utf-8"))
            submitted = receipt["submitted_ns"]
            digest = receipt["prompt_sha256"]
            if not isinstance(submitted, int) or not isinstance(digest, str):
                continue
            target = receipt.get("transcript_path")
            if isinstance(target, str) and target and Path(target).resolve() != transcript.resolve():
                continue
            if submitted <= after:
                path.unlink(missing_ok=True)
            else:
                yield digest, submitted
        except (OSError, ValueError, KeyError, TypeError) as exc:
            logger.warning("could not read Cursor submission receipt %s: %s", path, exc)
