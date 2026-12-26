"""Slice the turns a host has logged since the last run into numbered transcripts.

Host-agnostic: everything specific to *this* host's log — where it is, how a
record is shaped — arrives through :class:`~memu.hosts.base.TranscriptSource`.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Collection, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

from filelock import FileLock

from memu.hosts.base import RecordKind, TranscriptReadError, TranscriptSource
from memu.hosts.bridging.layout import _atomic_write_json
from memu.hosts.bridging.windowing import (
    COALESCE_MAX_SEGMENTS,
    MEMORY_WINDOW_BYTES,
    SKILL_WINDOW_BYTES,
    PreparedWindow,
    plan_outputs,
    serialize_windows_metadata,
    split_session_windows,
)
from memu.hosts.bridging.windowing import last_timestamp as _last_timestamp

logger = logging.getLogger(__name__)


def _windows_metadata_path(out_dir: Path) -> Path:
    return out_dir / ".windows.json"


def _clear_prepared_dir(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.jsonl"):
        stale.unlink()
    _windows_metadata_path(out_dir).unlink(missing_ok=True)


def _iter_unstopped_paths(
    source: TranscriptSource,
    *,
    skip: set[str],
    partial_keys: set[str],
    stopped_regions: set[str],
) -> Iterator[tuple[Path, str, str]]:
    for path in source.discover():
        if source.session_id(path) in skip:
            continue
        key = source.key(path)
        region = source.scan_region(path)
        if region in stopped_regions and key not in partial_keys:
            continue
        yield path, key, region


def _collect_candidate_windows(
    source: TranscriptSource,
    manifest: dict[str, Any],
    *,
    skip_sessions: Collection[str],
    window_capacity: int,
    memory_budget_bytes: int | None,
    skill_budget_bytes: int | None,
    include_prior_context: bool,
) -> tuple[list[list[PreparedWindow]], dict[str, dict[str, object]]]:
    partial_keys = {key for key, value in manifest.items() if isinstance(value, dict) and value.get("partial") is True}
    sessions_windows: list[list[PreparedWindow]] = []
    observed: dict[str, dict[str, object]] = {}
    stopped_regions: set[str] = set()
    collected_windows = 0

    for path, key, region in _iter_unstopped_paths(
        source,
        skip=set(skip_sessions),
        partial_keys=partial_keys,
        stopped_regions=stopped_regions,
    ):
        previous = manifest.get(key)
        try:
            read = source.read_incremental(path, previous)
            if previous is None and read.start == 0:
                inherited = source.branch_start(path, read.records, manifest)
                if inherited > 0:
                    read = replace(read, start=inherited)
        except TranscriptReadError as exc:
            logger.warning("skipping unreadable transcript %s: %s", key, exc.cause)
            continue

        new_records = read.records[read.new_start :]
        if read.changed and not any(source.classify(record) is not RecordKind.OTHER for record in new_records):
            observed[key] = {**read.cursor, "last_timestamp": _last_timestamp(source, read.records)}
        elif read.changed and collected_windows < window_capacity:
            windows, tail_ts = split_session_windows(
                source,
                path,
                key,
                read,
                memory_budget_bytes=memory_budget_bytes,
                skill_budget_bytes=skill_budget_bytes,
                include_prior_context=include_prior_context,
            )
            if windows:
                sessions_windows.append(windows)
                collected_windows += len(windows)
            else:
                observed[key] = {**read.cursor, "last_timestamp": tail_ts}
        elif not read.changed and previous is not None:
            if key in partial_keys:
                observed[key] = {**read.cursor, "last_timestamp": previous.get("last_timestamp")}
            stopped_regions.add(region)

    return sessions_windows, observed


def prepare_transcripts(
    source: TranscriptSource,
    out_dir: Path,
    manifest_path: Path,
    max_jobs: int,
    pending_path: Path,
    skip_sessions: Collection[str] = (),
    *,
    memory_budget_bytes: int | None = MEMORY_WINDOW_BYTES,
    skill_budget_bytes: int | None = SKILL_WINDOW_BYTES,
    coalesce_small_sessions: bool = False,
    include_prior_context: bool = False,
    stage_changes_only: bool = False,
) -> int:
    """Extract new session turns into budget-bounded numbered transcripts and *stage* the cursor.

    Scans the host's sessions newest-first, asking each source to interpret its
    promoted cursor at ``manifest_path``. Append-only sources stream-skip
    already-committed prefixes; sources with rewrite generations can invalidate
    that offset. The first already-seen session with no new records ends the
    scan in its region (except sessions marked ``partial: true`` that still have
    remaining windows from an earlier split run). Sessions whose new records are
    all ``OTHER`` (or dehydrate to empty across both tracks) are staged as seen
    without consuming job capacity.

    Oversized deltas are split along compaction boundaries first, then user-turn
    boundaries, staying within ``memory_budget_bytes`` / ``skill_budget_bytes``.
    When ``coalesce_small_sessions`` is enabled, adjacent small single-window
    sessions are packed together with structured ``session_start`` delimiters.
    ``max_jobs`` caps the number of emitted output groups (so up to
    ``max_jobs * COALESCE_MAX_SEGMENTS`` tiny sessions may pack into one run,
    while oversized sessions stop at ``max_jobs`` prefix windows with
    ``partial: true``).

    Returns the number of transcript pairs written.
    """
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    window_capacity = max_jobs * COALESCE_MAX_SEGMENTS if coalesce_small_sessions else max_jobs
    sessions_windows, observed = _collect_candidate_windows(
        source,
        manifest,
        skip_sessions=skip_sessions,
        window_capacity=window_capacity,
        memory_budget_bytes=memory_budget_bytes,
        skill_budget_bytes=skill_budget_bytes,
        include_prior_context=include_prior_context,
    )

    outputs = plan_outputs(
        sessions_windows,
        max_jobs=max_jobs,
        coalesce_small_sessions=coalesce_small_sessions,
        memory_budget_bytes=memory_budget_bytes,
        skill_budget_bytes=skill_budget_bytes,
        include_prior_context=include_prior_context,
    )

    _clear_prepared_dir(out_dir)

    for idx, output in enumerate(outputs, start=1):
        (out_dir / f"{idx}.jsonl").write_text("\n".join(output.memory_lines) + "\n", encoding="utf-8")
        (out_dir / f"{idx}_full.jsonl").write_text("\n".join(output.skill_lines) + "\n", encoding="utf-8")
        for segment in output.segments:
            observed[segment.key] = segment.cursor_at_end()

    if outputs:
        _windows_metadata_path(out_dir).write_text(serialize_windows_metadata(outputs), encoding="utf-8")

    staged = (
        {
            key: {"before": manifest.get(key), "after": value}
            for key, value in observed.items()
            if value != manifest.get(key)
        }
        if stage_changes_only
        else {**manifest, **observed}
    )
    _atomic_write_json(pending_path, staged)
    return len(outputs)


def promote_session_changes(
    manifest_path: Path, pending_path: Path, *, segments: Collection[dict[str, Any]] | None = None
) -> None:
    """Merge only the sessions acknowledged by one successful run."""
    if not pending_path.is_file():
        return
    changes = json.loads(pending_path.read_text(encoding="utf-8"))
    if segments is not None:
        # A split session can span batches. Keep the original prepare baseline.
        changes = {
            seg["key"]: {"before": changes[seg["key"]]["before"], "after": seg["cursor"]}
            for seg in segments
            if seg["key"] in changes
        }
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
    if segments is None:
        pending_path.unlink(missing_ok=True)
