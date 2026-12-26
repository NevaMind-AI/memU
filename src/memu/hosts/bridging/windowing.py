"""Budgeted session windowing and short-session coalescing for bridging transcripts.

Splits oversized or multi-compaction session deltas into bounded windows that
stay comfortably under CLI tool output caps (for example, Pi's 50 KB ``read``
truncation limit) while preserving turn boundaries, and coalesces adjacent
small sessions with structured JSON delimiters.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from memu.hosts.base import RecordKind, TranscriptRead, TranscriptSource
from memu.hosts.bridging.dehydrate import build_prior_context_boundary, build_session_boundary

MEMORY_WINDOW_BYTES = 32 * 1024
SKILL_WINDOW_BYTES = 45 * 1024
COALESCE_MAX_SINGLE_MEMORY_BYTES = 16 * 1024
COALESCE_MAX_SINGLE_SKILL_BYTES = 20 * 1024
COALESCE_MAX_SEGMENTS = 6
PRIOR_CONTEXT_MAX_BYTES = 3072


@dataclass(frozen=True)
class _ProjectedItem:
    abs_line: int
    end_line: int
    is_compaction_start: bool
    compaction_summary: str | None
    is_turn_start: bool
    memory_line: str | None
    skill_line: str | None
    timestamp: str | None
    record_timestamp: str | None


@dataclass(frozen=True)
class PreparedWindow:
    """One contiguous range of mineable turns inside a single session."""

    key: str
    session_id: str
    part_index: int
    total_parts: int
    start_line: int
    end_line: int
    total_source_lines: int
    base_cursor: dict[str, Any]
    memory_lines: tuple[str, ...]
    skill_lines: tuple[str, ...]
    last_timestamp: str | None
    cwd: str | None
    prior_memory_lines: tuple[str, ...] = ()
    prior_compaction_summary: str | None = None
    # Memory line offsets and original turn times are used only while rendering the group.
    memory_turn_starts: tuple[tuple[int, str | None], ...] = ()

    @property
    def is_partial(self) -> bool:
        return self.end_line < self.total_source_lines

    @property
    def memory_bytes(self) -> int:
        return _lines_bytes(self.memory_lines)

    @property
    def skill_bytes(self) -> int:
        return _lines_bytes(self.skill_lines)

    def cursor_at_end(self) -> dict[str, Any]:
        cursor: dict[str, Any] = {**self.base_cursor, "lines": self.end_line, "last_timestamp": self.last_timestamp}
        if self.is_partial:
            cursor["partial"] = True
        else:
            cursor.pop("partial", None)
        return cursor


@dataclass(frozen=True)
class EmittedOutput:
    """One numbered ``<idx>.jsonl`` / ``<idx>_full.jsonl`` transcript pair."""

    memory_lines: tuple[str, ...]
    skill_lines: tuple[str, ...]
    segments: tuple[PreparedWindow, ...]
    prior_context: str | None = None

    @property
    def memory_bytes(self) -> int:
        return _lines_bytes(self.memory_lines)

    @property
    def skill_bytes(self) -> int:
        return _lines_bytes(self.skill_lines)


def _line_bytes(line: str) -> int:
    return len(line.encode("utf-8")) + 1


def _lines_bytes(lines: tuple[str, ...]) -> int:
    return sum(_line_bytes(line) for line in lines)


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
) -> tuple[list[_ProjectedItem], str | None, str | None]:
    items: list[_ProjectedItem] = []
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
            _ProjectedItem(
                abs_line=abs_line,
                end_line=abs_line + 1,
                is_compaction_start=pending_compaction,
                compaction_summary=pending_summary,
                is_turn_start=source.is_turn_start(record),
                memory_line=memory_line,
                skill_line=skill_line,
                timestamp=last_ts,
                record_timestamp=stamp,
            )
        )
        pending_compaction = False
        pending_summary = None

    return items, last_ts, cwd


def _next_cut_index(
    items: list[_ProjectedItem],
    win_start: int,
    mem_budget: int | None,
    skill_budget: int | None,
) -> int:
    mem_bytes = 0
    skill_bytes = 0
    last_compaction_idx: int | None = None
    last_turn_idx: int | None = None

    for idx in range(win_start, len(items)):
        item = items[idx]
        if idx > win_start:
            if item.is_compaction_start:
                last_compaction_idx = idx
            elif item.is_turn_start:
                last_turn_idx = idx
        add_mem = _line_bytes(item.memory_line) if item.memory_line else 0
        add_sk = _line_bytes(item.skill_line) if item.skill_line else 0
        mem_over = mem_budget is not None and (mem_bytes + add_mem > mem_budget)
        skill_over = skill_budget is not None and (skill_bytes + add_sk > skill_budget)
        if mem_over or skill_over:
            if idx == win_start:
                return idx + 1
            if last_compaction_idx is not None:
                return last_compaction_idx
            if last_turn_idx is not None:
                return last_turn_idx
            return idx
        mem_bytes += add_mem
        skill_bytes += add_sk
    return len(items)


def _partition_items(
    items: list[_ProjectedItem],
    mem_budget: int | None,
    skill_budget: int | None,
) -> list[list[_ProjectedItem]]:
    slices: list[list[_ProjectedItem]] = []
    win_start = 0
    while win_start < len(items):
        cut = _next_cut_index(items, win_start, mem_budget, skill_budget)
        slices.append(items[win_start:cut])
        win_start = cut
    return slices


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
    session_cwd = delta_cwd or prior_cwd
    slices = _partition_items(items, memory_budget_bytes, skill_budget_bytes)
    total_parts = len(slices)
    session_id = source.session_id(path)
    base_cursor = dict(read.cursor)

    windows: list[PreparedWindow] = []
    rolling_prior = prior_memory
    for part_idx, chunk in enumerate(slices, start=1):
        mem_lines: list[str] = []
        starts: list[tuple[int, str | None]] = []
        for item in chunk:
            if item.memory_line is not None:
                if not mem_lines or item.is_turn_start:
                    starts.append((len(mem_lines), item.record_timestamp))
                mem_lines.append(item.memory_line)
        skill_lines = tuple(item.skill_line for item in chunk if item.skill_line is not None)
        is_last = part_idx == total_parts
        end_line = read.total_lines if is_last else chunk[-1].end_line
        chunk_ts = (fallback_ts if is_last else chunk[-1].timestamp) or fallback_ts
        comp_summary = chunk[0].compaction_summary or (prior_summary if part_idx == 1 else None)
        windows.append(
            PreparedWindow(
                key=key,
                session_id=session_id,
                part_index=part_idx,
                total_parts=total_parts,
                start_line=chunk[0].abs_line,
                end_line=end_line,
                total_source_lines=read.total_lines,
                base_cursor=base_cursor,
                memory_lines=tuple(mem_lines),
                memory_turn_starts=tuple(starts),
                skill_lines=skill_lines,
                last_timestamp=chunk_ts,
                cwd=session_cwd,
                prior_memory_lines=rolling_prior if include_prior_context else (),
                prior_compaction_summary=comp_summary if include_prior_context else None,
            )
        )
        if mem_lines:
            rolling_prior = tuple(mem_lines[-3:])
    return windows, fallback_ts


def _is_coalesceable(
    window: PreparedWindow,
    *,
    memory_budget_bytes: int | None,
    skill_budget_bytes: int | None,
) -> bool:
    mem_cap = (
        min(COALESCE_MAX_SINGLE_MEMORY_BYTES, memory_budget_bytes // 2)
        if memory_budget_bytes is not None
        else COALESCE_MAX_SINGLE_MEMORY_BYTES
    )
    skill_cap = (
        min(COALESCE_MAX_SINGLE_SKILL_BYTES, skill_budget_bytes // 2)
        if skill_budget_bytes is not None
        else COALESCE_MAX_SINGLE_SKILL_BYTES
    )
    return window.total_parts == 1 and window.memory_bytes <= mem_cap and window.skill_bytes <= skill_cap


def _group_windows(
    ordered_windows: list[PreparedWindow],
    *,
    coalesce_small_sessions: bool,
    memory_budget_bytes: int | None,
    skill_budget_bytes: int | None,
) -> list[list[PreparedWindow]]:
    if not coalesce_small_sessions:
        return [[w] for w in ordered_windows]

    groups: list[list[PreparedWindow]] = []
    current: list[PreparedWindow] = []
    cur_mem = 0
    cur_skill = 0

    for window in ordered_windows:
        if not _is_coalesceable(
            window,
            memory_budget_bytes=memory_budget_bytes,
            skill_budget_bytes=skill_budget_bytes,
        ):
            if current:
                groups.append(current)
                current = []
                cur_mem = 0
                cur_skill = 0
            groups.append([window])
            continue

        mem_next = cur_mem + window.memory_bytes + 256
        skill_next = cur_skill + window.skill_bytes + 256
        exceeds_mem = memory_budget_bytes is not None and mem_next > memory_budget_bytes
        exceeds_skill = skill_budget_bytes is not None and skill_next > skill_budget_bytes
        if current and (len(current) >= COALESCE_MAX_SEGMENTS or exceeds_mem or exceeds_skill):
            groups.append(current)
            current = []
            cur_mem = 0
            cur_skill = 0
        current.append(window)
        cur_mem += window.memory_bytes + 256
        cur_skill += window.skill_bytes + 256

    if current:
        groups.append(current)
    return groups


def _append_to_tracks(
    mem_out: list[str],
    skill_out: list[str],
    line: str | None,
    *,
    has_mem: bool,
    has_skill: bool,
) -> None:
    if not line:
        return
    if has_mem:
        mem_out.append(line)
    if has_skill:
        skill_out.append(line)


def _window_boundary_marker(window: PreparedWindow, *, idx: int, total: int, is_coalesced: bool) -> str | None:
    if is_coalesced:
        return build_session_boundary(
            boundary="session_start",
            segment=f"{idx}/{total}",
            key=window.key,
            session_id=window.session_id,
            timestamp=window.last_timestamp,
            cwd=window.cwd,
        )
    if window.total_parts > 1:
        return build_session_boundary(
            boundary="window_start",
            part=f"{window.part_index}/{window.total_parts}",
            lines=f"{window.start_line + 1}-{window.end_line}",
            key=window.key,
            session_id=window.session_id,
            timestamp=window.last_timestamp,
            cwd=window.cwd,
        )
    return None


def _chronological_memory(group: list[PreparedWindow], budget: int | None) -> tuple[str, ...] | None:
    """Merge complete turns for memory only. Never use session activity as the time of a user request."""
    turns: list[tuple[datetime, int, int, int]] = []
    for idx, window in enumerate(group):
        previous = None
        starts = window.memory_turn_starts
        if window.memory_lines and not starts:
            return None
        for pos, (start, stamp) in enumerate(starts):
            try:
                when = datetime.fromisoformat(stamp or "")
            except ValueError:
                return None
            if when.tzinfo is None or (previous is not None and when < previous):
                return None
            previous = when
            end = starts[pos + 1][0] if pos + 1 < len(starts) else len(window.memory_lines)
            turns.append((when, idx, start, end))

    ordered = sorted(turns, key=lambda turn: turn[0])
    if ordered == turns:
        return None

    lines: list[str] = []
    active = None
    for _, idx, start, end in ordered:
        window = group[idx]
        if idx != active:
            # A resumed segment keeps its original identity, including its workspace.
            lines.append(
                build_session_boundary(
                    boundary="session_start",
                    segment=f"{idx + 1}/{len(group)}",
                    key=window.key,
                    session_id=window.session_id,
                    cwd=window.cwd,
                )
            )
            active = idx
        lines.extend(window.memory_lines[start:end])
    result = tuple(lines)
    if budget is not None and _lines_bytes(result) > budget:
        return None
    return result


def _render_group(
    group: list[PreparedWindow], *, include_prior_context: bool, memory_budget_bytes: int | None
) -> EmittedOutput:
    mem_out: list[str] = []
    skill_out: list[str] = []
    prior_parts: list[str] = []
    is_coalesced = len(group) > 1

    for idx, window in enumerate(group, start=1):
        has_mem = bool(window.memory_lines)
        has_skill = bool(window.skill_lines)
        marker = _window_boundary_marker(window, idx=idx, total=len(group), is_coalesced=is_coalesced)
        _append_to_tracks(mem_out, skill_out, marker, has_mem=has_mem, has_skill=has_skill)

        if (
            include_prior_context
            and (has_mem or has_skill)
            and (window.prior_memory_lines or window.prior_compaction_summary)
        ):
            prior_marker = build_prior_context_boundary(
                window.prior_memory_lines,
                compaction_summary=window.prior_compaction_summary,
                max_bytes=PRIOR_CONTEXT_MAX_BYTES,
            )
            if prior_marker:
                prior_parts.append(prior_marker)

        mem_out.extend(window.memory_lines)
        skill_out.extend(window.skill_lines)

    ordered = _chronological_memory(group, memory_budget_bytes) if is_coalesced else None
    return EmittedOutput(
        memory_lines=ordered or tuple(mem_out),
        skill_lines=tuple(skill_out),
        segments=tuple(group),
        prior_context="\n".join(prior_parts) if prior_parts else None,
    )


def plan_outputs(
    sessions_newest_first: list[list[PreparedWindow]],
    *,
    max_jobs: int,
    coalesce_small_sessions: bool,
    memory_budget_bytes: int | None,
    skill_budget_bytes: int | None,
    include_prior_context: bool,
) -> list[EmittedOutput]:
    """Select newest sessions/prefixes up to ``max_jobs`` outputs, then emit oldest-first."""
    if max_jobs <= 0:
        return []

    selected_newest_first: list[list[PreparedWindow]] = []
    remaining_slots = max_jobs if not coalesce_small_sessions else max_jobs * COALESCE_MAX_SEGMENTS
    for session_windows in sessions_newest_first:
        if remaining_slots <= 0:
            break
        if len(session_windows) <= remaining_slots:
            selected_newest_first.append(session_windows)
            remaining_slots -= len(session_windows)
        else:
            # Always keep a chronological prefix within one session so cursors stay contiguous.
            selected_newest_first.append(session_windows[:remaining_slots])
            remaining_slots = 0

    def _build_groups(candidates: list[list[PreparedWindow]]) -> list[list[PreparedWindow]]:
        oldest_first: list[PreparedWindow] = []
        for session_windows in reversed(candidates):
            oldest_first.extend(session_windows)
        return _group_windows(
            oldest_first,
            coalesce_small_sessions=coalesce_small_sessions,
            memory_budget_bytes=memory_budget_bytes,
            skill_budget_bytes=skill_budget_bytes,
        )

    groups = _build_groups(selected_newest_first)
    while len(groups) > max_jobs and selected_newest_first:
        # Trim the oldest included session from the tail (preserving its chronological prefix
        # or dropping it whole) so the newest sessions stay selected.
        oldest = selected_newest_first[-1]
        if len(oldest) > 1:
            selected_newest_first[-1] = oldest[:-1]
        else:
            selected_newest_first.pop()
        groups = _build_groups(selected_newest_first)

    return [
        _render_group(group, include_prior_context=include_prior_context, memory_budget_bytes=memory_budget_bytes)
        for group in groups
    ]


def serialize_windows_metadata(outputs: list[EmittedOutput]) -> str:
    """Serialize prepared window -> session cursor metadata for streaming micro-commit."""
    payload: dict[str, Any] = {}
    for idx, output in enumerate(outputs, start=1):
        entries: list[dict[str, Any]] = [
            {
                "key": seg.key,
                "session_id": seg.session_id,
                "start_line": seg.start_line,
                "end_line": seg.end_line,
                "part": f"{seg.part_index}/{seg.total_parts}",
                "partial": seg.is_partial,
                "cursor": seg.cursor_at_end(),
                "memory_bytes": seg.memory_bytes,
                "skill_bytes": seg.skill_bytes,
            }
            for seg in output.segments
        ]
        if output.prior_context and entries:
            entries[0]["prior_context"] = output.prior_context
        payload[str(idx)] = entries
    return json.dumps(payload, indent=2)
