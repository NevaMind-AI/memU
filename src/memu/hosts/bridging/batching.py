"""Dynamic worker batch planning for prepared bridging jobs.

Small prepared transcript outputs are coalesced into shared headless worker
invocations (up to ``WORKER_BATCH_MAX_BYTES``), while split windows from large
sessions are automatically isolated to one worker invocation per window and
committed immediately afterward.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

WORKER_BATCH_MAX_BYTES = 50 * 1024
ISOLATED_OUTPUT_THRESHOLD_BYTES = 24 * 1024
WORKER_BATCH_MAX_OUTPUTS = 4
DEFAULT_BATCH_WALL_BUDGET_SECONDS = 20 * 60
BATCH_BUDGET_ENV = "MEMU_MEMORIZE_BATCH_BUDGET_SECONDS"


@dataclass(frozen=True)
class WorkerBatch:
    """One bounded batch of prepared outputs to execute and commit together."""

    output_indices: tuple[int, ...]
    job_files: tuple[str, ...]
    total_bytes: int
    is_isolated: bool
    segments: tuple[dict[str, Any], ...]


def batch_wall_budget_seconds() -> float:
    """Resolve the soft multi-batch wall-clock cap from the environment."""
    raw = os.environ.get(BATCH_BUDGET_ENV, "").strip()
    if not raw:
        return float(DEFAULT_BATCH_WALL_BUDGET_SECONDS)
    try:
        parsed = float(raw)
    except ValueError:
        return float(DEFAULT_BATCH_WALL_BUDGET_SECONDS)
    if not math.isfinite(parsed) or parsed <= 0:
        return float(DEFAULT_BATCH_WALL_BUDGET_SECONDS)
    return parsed


def _load_windows_metadata(sessions_dir: Path) -> dict[int, list[dict[str, Any]]]:
    meta_path = sessions_dir / ".windows.json"
    if not meta_path.is_file():
        return {}
    try:
        raw = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    out: dict[int, list[dict[str, Any]]] = {}
    for key, entries in raw.items():
        if str(key).isdigit() and isinstance(entries, list):
            out[int(key)] = [dict(item) for item in entries if isinstance(item, dict)]
    return out


def _output_stats(
    sessions_dir: Path,
    idx: int,
    entries: list[dict[str, Any]],
) -> tuple[int, bool]:
    if entries:
        total_bytes = sum(int(e.get("memory_bytes", 0)) + int(e.get("skill_bytes", 0)) for e in entries)
        is_split = any(isinstance(e.get("part"), str) and e["part"] != "1/1" for e in entries)
        return total_bytes, is_split

    mem_path = sessions_dir / f"{idx}.jsonl"
    skill_path = sessions_dir / f"{idx}_full.jsonl"
    mem_size = mem_path.stat().st_size if mem_path.is_file() else 0
    skill_size = skill_path.stat().st_size if skill_path.is_file() else 0
    return mem_size + skill_size, False


def _job_files_for_indices(jobs_dir: Path, indices: tuple[int, ...], num_outputs: int) -> tuple[str, ...]:
    jobs: list[str] = []
    has_skill = False
    for idx in indices:
        mem_job = f"{idx}.txt"
        if (jobs_dir / mem_job).is_file():
            jobs.append(mem_job)
    for idx in indices:
        skill_job = f"{num_outputs + idx}.txt"
        if (jobs_dir / skill_job).is_file():
            jobs.append(skill_job)
            has_skill = True
    resource_job = f"{2 * num_outputs + 1}.txt"
    if has_skill and (jobs_dir / resource_job).is_file():
        jobs.append(resource_job)
    return tuple(jobs)


def _make_batch(
    jobs_dir: Path,
    indices: list[int],
    num_outputs: int,
    total_bytes: int,
    *,
    is_isolated: bool,
    meta: dict[int, list[dict[str, Any]]],
) -> WorkerBatch:
    index_tuple = tuple(indices)
    segments = tuple(seg for idx in index_tuple for seg in meta.get(idx, []))
    return WorkerBatch(
        output_indices=index_tuple,
        job_files=_job_files_for_indices(jobs_dir, index_tuple, num_outputs),
        total_bytes=total_bytes,
        is_isolated=is_isolated,
        segments=segments,
    )


def plan_worker_batches(
    sessions_dir: Path,
    jobs_dir: Path,
    num_outputs: int,
    *,
    max_batch_bytes: int = WORKER_BATCH_MAX_BYTES,
    isolated_threshold_bytes: int = ISOLATED_OUTPUT_THRESHOLD_BYTES,
    max_outputs_per_batch: int = WORKER_BATCH_MAX_OUTPUTS,
) -> list[WorkerBatch]:
    """Pack small prepared outputs together while isolating large or split windows."""
    if num_outputs <= 0:
        return []

    meta = _load_windows_metadata(sessions_dir)
    batches: list[WorkerBatch] = []
    current_indices: list[int] = []
    current_bytes = 0

    for idx in range(1, num_outputs + 1):
        entries = meta.get(idx, [])
        size_bytes, is_split = _output_stats(sessions_dir, idx, entries)
        isolate = is_split or size_bytes > isolated_threshold_bytes
        if isolate:
            if current_indices:
                batches.append(
                    _make_batch(jobs_dir, current_indices, num_outputs, current_bytes, is_isolated=False, meta=meta)
                )
                current_indices = []
                current_bytes = 0
            batches.append(_make_batch(jobs_dir, [idx], num_outputs, size_bytes, is_isolated=True, meta=meta))
            continue

        if current_indices and (
            len(current_indices) >= max_outputs_per_batch or current_bytes + size_bytes > max_batch_bytes
        ):
            batches.append(
                _make_batch(jobs_dir, current_indices, num_outputs, current_bytes, is_isolated=False, meta=meta)
            )
            current_indices = []
            current_bytes = 0

        current_indices.append(idx)
        current_bytes += size_bytes

    if current_indices:
        batches.append(_make_batch(jobs_dir, current_indices, num_outputs, current_bytes, is_isolated=False, meta=meta))

    return batches
