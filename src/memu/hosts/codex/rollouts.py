"""Resolve the live prefixes of paginated Codex rollout files after thread/revert."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from uuid import UUID

logger = logging.getLogger(__name__)


def rollout_ids(path: Path) -> tuple[str, str]:
    """Return (logical thread, physical rollout). Reverts append a second UUID."""
    stem = path.stem
    try:
        rollout = str(UUID(stem[-36:]))
    except ValueError:
        return stem, stem
    prefix, separator, suffix = stem.rpartition("_")
    if stem.startswith("rollout-") and separator and suffix == rollout:
        try:
            return str(UUID(prefix[-36:])), rollout
        except ValueError:
            pass
    return rollout, rollout


def _history_base(path: Path) -> tuple[str, int] | None:
    """Read only the session header. An independent fork can retain an older prefix."""
    try:
        with path.open("rb") as stream:
            header = json.loads(stream.readline())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        logger.warning("cannot resolve Codex history base for %s: %s", path.name, exc)
        return None
    if not isinstance(header, dict) or header.get("type") != "session_meta":
        return None
    payload = header.get("payload")
    base = payload.get("history_base") if isinstance(payload, dict) else None
    if not isinstance(base, dict):
        return None
    parent, end = base.get("thread_id"), base.get("end_ordinal_exclusive")
    if isinstance(parent, str) and isinstance(end, int) and end > 0:
        return parent, end
    return None


def rollout_limits(paths: list[Path]) -> dict[Path, int]:
    """Map superseded files to their exclusive ordinal cutoff, zero if unreachable."""
    if not any("_" in path.name for path in paths):
        return {}

    files: dict[str, Path] = {}
    heads: dict[str, str] = {}
    for path in paths:
        thread, rollout = rollout_ids(path)
        if rollout == path.stem:
            continue
        files[rollout] = path
        # Codex allocates time-ordered UUIDv7s. File mtime can change independently.
        if thread == rollout:
            heads.setdefault(thread, rollout)
        elif heads.get(thread, thread) == thread or rollout > heads[thread]:
            heads[thread] = rollout

    superseded = files.keys() - set(heads.values())
    if not superseded:
        return {}
    limits = {files[key]: 0 for key in superseded}
    # A second revert can jump back across several revisions. Follow only live
    # chains, retaining the union of prefixes still referenced by any fork.
    for head in heads.values():
        base = _history_base(files[head])
        while base is not None:
            parent, end = base
            if parent not in superseded or limits[files[parent]] >= end:
                break
            limits[files[parent]] = end
            base = _history_base(files[parent])
    return limits
