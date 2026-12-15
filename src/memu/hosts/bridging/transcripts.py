"""Slice the turns a host has logged since the last run into numbered transcripts.

Host-agnostic: everything specific to *this* host's log — where it is, how a
record is shaped — arrives through :class:`~memu.hosts.base.TranscriptSource`.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Collection
from pathlib import Path

from filelock import FileLock

from memu.hosts.base import RecordKind, TranscriptRead, TranscriptReadError, TranscriptSource
from memu.hosts.bridging.layout import _atomic_write_json

logger = logging.getLogger(__name__)


def _split(source: TranscriptSource, path: Path, records: list[str]) -> tuple[list[str], list[str]]:
    """Partition records into (conversation only, conversation + bounded tool calls)."""
    messages: list[str] = []
    full: list[str] = []
    for record in records:
        kind = source.classify(record)
        if kind is RecordKind.MESSAGE:
            clean = source.sanitize(path, record)
            if memory_line := source.project_track(clean, "memory"):
                messages.append(memory_line)
            if skill_line := source.project_track(clean, "skill"):
                full.append(skill_line)
        elif kind is RecordKind.TOOL:
            clean = source.sanitize(path, record)
            if skill_line := source.project_track(clean, "skill"):
                full.append(skill_line)
    return messages, full


def _last_timestamp(source: TranscriptSource, records: list[str]) -> str | None:
    for record in reversed(records):
        if stamp := source.timestamp(record):
            return stamp
    return None


def _collect_sessions(
    source: TranscriptSource,
    manifest: dict[str, dict[str, object]],
    max_jobs: int,
    skip: set[str],
) -> tuple[list[tuple[Path, str, TranscriptRead, list[str], list[str]]], dict[str, dict[str, object]]]:
    pending: list[tuple[Path, str, TranscriptRead, list[str], list[str]]] = []
    observed: dict[str, dict[str, object]] = {}
    stopped_regions: set[str] = set()
    for path in source.discover():
        region = source.scan_region(path)
        if region in stopped_regions or source.session_id(path) in skip:
            continue
        key = source.key(path)
        previous = manifest.get(key)
        try:
            read = source.read_incremental(path, previous)
        except TranscriptReadError as exc:
            logger.warning("skipping unreadable transcript %s: %s", key, exc.cause)
            continue
        if not read.changed:
            if previous is not None:
                # Already recorded and unchanged; older sessions in this region cannot be newer.
                stopped_regions.add(region)
            continue
        delta = read.records[read.start :]
        if not any(source.classify(record) is not RecordKind.OTHER for record in delta):
            observed[key] = {**read.cursor, "last_timestamp": _last_timestamp(source, read.records)}
        elif len(pending) < max_jobs:
            messages, full = _split(source, path, delta)
            if messages or full:
                pending.append((path, key, read, messages, full))
            else:
                observed[key] = {**read.cursor, "last_timestamp": _last_timestamp(source, read.records)}
    return pending, observed


def prepare_transcripts(
    source: TranscriptSource,
    out_dir: Path,
    manifest_path: Path,
    max_jobs: int,
    pending_path: Path,
    skip_sessions: Collection[str] = (),
    *,
    stage_changes_only: bool = False,
) -> int:
    """Extract new session turns into numbered transcripts and *stage* the cursor.

    Scans the host's sessions newest-first, asking each source to interpret its
    promoted cursor at ``manifest_path``. Append-only sources use a line count;
    sources with rewrite generations can invalidate that offset. The first
    already-seen session with no new records ends the scan — older sessions cannot
    hold newer activity. Sessions whose new records are all ``OTHER`` (or dehydrate
    to empty across both tracks) are staged as seen without consuming job capacity.
    The latest ``max_jobs`` sessions with mineable records are written oldest-first
    as ``<idx>.jsonl`` (conversation) and ``<idx>_full.jsonl`` (conversation plus
    tool calls), with ``idx`` from 1.

    The promoted cursor is read here but never written: the advanced cursor
    goes to ``pending_path``, and only a successful ``commit`` promotes it. So
    a bare ``prepare`` — or a run that dies before commit — leaves the durable
    cursor untouched, and every unmined turn stays selectable next time.
    With ``stage_changes_only``, record the before and after cursors for this
    run's sessions so a later commit can merge them with other completed runs.

    ``skip_sessions`` holds the ids of the bridging runs' own sessions
    (:mod:`memu.hosts.bridging.self_sessions`). They are passed over rather than
    ending the scan: they are the newest transcripts on disk, so stopping there
    would hide every real session underneath them.

    Returns the number of sessions written. Zero is the correct, common outcome
    on a quiet day.
    """
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    pending, observed = _collect_sessions(source, manifest, max_jobs, set(skip_sessions))

    # Keep the latest max_jobs, then emit oldest-first so idx counts up with mtime.
    selected = pending[:max_jobs]
    selected.reverse()

    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.jsonl"):
        stale.unlink()

    for idx, (_path, key, read, messages, full) in enumerate(selected, start=1):
        (out_dir / f"{idx}.jsonl").write_text("\n".join(messages) + "\n", encoding="utf-8")
        (out_dir / f"{idx}_full.jsonl").write_text("\n".join(full) + "\n", encoding="utf-8")

        observed[key] = {**read.cursor, "last_timestamp": _last_timestamp(source, read.records)}

    staged = (
        {key: {"before": manifest.get(key), "after": value} for key, value in observed.items()}
        if stage_changes_only
        else {**manifest, **observed}
    )
    _atomic_write_json(pending_path, staged)
    return len(selected)


def promote_session_changes(manifest_path: Path, pending_path: Path) -> None:
    """Merge only the sessions acknowledged by one successful run."""
    if not pending_path.is_file():
        return
    changes = json.loads(pending_path.read_text(encoding="utf-8"))
    with FileLock(str(manifest_path) + ".lock", timeout=10):
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
        for key, change in changes.items():
            current = manifest.get(key)
            after = change["after"]
            # Another commit may have advanced this session since prepare.
            # Offsets are comparable only within the same transcript generation.
            if current == change["before"] or (
                current is not None
                and current.get("container") == after.get("container")
                and current.get("generation") == after.get("generation")
                and current["lines"] < after["lines"]
            ):
                manifest[key] = after
        _atomic_write_json(manifest_path, manifest)
    pending_path.unlink(missing_ok=True)
