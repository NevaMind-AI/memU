"""Translate raw host records into track projections for Memorize windowing."""

from __future__ import annotations

from pathlib import Path

from memu.app.memorize.windowing import (
    MEMORY_WINDOW_BYTES,
    SKILL_WINDOW_BYTES,
    PreparedWindow,
    ProjectedItem,
    window_projected,
)
from memu.hosts.base import RecordKind, TranscriptRead, TranscriptSource


def last_timestamp(source: TranscriptSource, records: list[str] | tuple[str, ...]) -> str | None:
    """Return the latest non-empty timestamp among ``records``."""
    for record in reversed(records):
        if stamp := source.timestamp(record):
            return stamp
    return None


def _collect_unstreamed_prior(
    source: TranscriptSource,
    records: list[str],
    *,
    include_prior: bool,
) -> tuple[list[str], str | None, str | None]:
    raw_prior: list[str] = []
    summary: str | None = None
    cwd: str | None = None
    for record in records:
        if cwd is None:
            cwd = source.cwd(record)
        if (comp := source.compaction_summary(record)) is not None:
            summary = comp
        elif include_prior and source.classify(record) is RecordKind.MESSAGE:
            raw_prior.append(record)
            if len(raw_prior) > 16:
                raw_prior.pop(0)
    return raw_prior, summary, cwd


def _extract_initial_prior(
    source: TranscriptSource,
    path: Path,
    read: TranscriptRead,
    *,
    include_prior: bool,
) -> tuple[tuple[str, ...], str | None, str | None]:
    """Collect read-only prior memory lines, latest compaction summary, and session cwd."""
    if read.offset == 0 and read.new_start > 0:
        raw_prior, summary, cwd = _collect_unstreamed_prior(
            source, read.records[: read.new_start], include_prior=include_prior
        )
    else:
        raw_prior = list(read.prior_records)
        summary = read.prior_compaction_summary
        cwd = next((found for record in raw_prior if (found := source.cwd(record)) is not None), None)

    if not include_prior:
        return (), summary, cwd

    prior_memory: list[str] = []
    for raw in raw_prior[-6:]:
        clean = source.sanitize(path, raw)
        if projected := source.project_track(clean, "memory"):
            prior_memory.append(projected)
    return tuple(prior_memory[-3:]), summary, cwd


def _project_delta_items(
    source: TranscriptSource,
    path: Path,
    read: TranscriptRead,
) -> tuple[list[ProjectedItem], str | None, str | None]:
    items: list[ProjectedItem] = []
    pending_compaction = False
    pending_summary: str | None = None
    last_ts = last_timestamp(source, read.prior_records)
    if last_ts is None and read.offset == 0 and read.new_start > 0:
        last_ts = last_timestamp(source, read.records[: read.new_start])
    cwd: str | None = None

    for rel_idx, record in enumerate(read.records[read.new_start :]):
        abs_line = read.offset + read.new_start + rel_idx
        if cwd is None:
            cwd = source.cwd(record)
        if stamp := source.timestamp(record):
            last_ts = stamp
        if (comp := source.compaction_summary(record)) is not None:
            pending_compaction = True
            if comp.strip():
                pending_summary = comp
        kind = source.classify(record)
        if kind not in (RecordKind.MESSAGE, RecordKind.TOOL):
            continue
        clean = source.sanitize(path, record)
        memory_line = source.project_track(clean, "memory") if kind is RecordKind.MESSAGE else None
        skill_line = source.project_track(clean, "skill")
        if memory_line is None and skill_line is None:
            continue
        items.append(
            ProjectedItem(
                abs_line=abs_line,
                end_line=abs_line + 1,
                is_compaction_start=pending_compaction,
                compaction_summary=pending_summary,
                is_turn_start=source.is_turn_start(record),
                memory_line=memory_line,
                skill_line=skill_line,
                timestamp=last_ts,
            )
        )
        pending_compaction = False
        pending_summary = None

    return items, last_ts, cwd


def split_session_windows(
    source: TranscriptSource,
    path: Path,
    key: str,
    read: TranscriptRead,
    *,
    memory_budget_bytes: int | None = MEMORY_WINDOW_BYTES,
    skill_budget_bytes: int | None = SKILL_WINDOW_BYTES,
    include_prior_context: bool = False,
) -> tuple[list[PreparedWindow], str | None]:
    """Split one session's delta into ordered budget-bounded windows."""
    items, fallback_ts, delta_cwd = _project_delta_items(source, path, read)
    if not items:
        tail_ts = last_timestamp(source, read.records) or fallback_ts
        return [], tail_ts

    prior_memory, prior_summary, prior_cwd = _extract_initial_prior(
        source,
        path,
        read,
        include_prior=include_prior_context,
    )
    windows = window_projected(
        items,
        key=key,
        session_id=source.session_id(path),
        total_source_lines=read.total_lines,
        base_cursor=dict(read.cursor),
        memory_budget_bytes=memory_budget_bytes,
        skill_budget_bytes=skill_budget_bytes,
        include_prior_context=include_prior_context,
        session_cwd=delta_cwd or prior_cwd,
        fallback_ts=fallback_ts,
        prior_memory=prior_memory,
        prior_summary=prior_summary,
    )
    return windows, fallback_ts
