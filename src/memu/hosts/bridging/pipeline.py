"""The record seam: prepare -> (the agent self-evolves) -> commit.

Three steps, of which only the first and last are code. The middle step is real
agent work — reading transcripts, making judgement calls, writing markdown — so
prepare's job is to leave behind a set of self-contained instruction files, and
commit's job is to pick up whatever the agent actually left on disk.

Nothing here knows what a Codex is. The host arrives as a
:class:`~memu.hosts.base.TranscriptSource`.
"""

from __future__ import annotations

import os
import shutil
import time
from collections.abc import Collection
from pathlib import Path
from typing import Any

from memu import events
from memu.agentic_backend import AgenticMemoryBackend
from memu.app.memorize.batching import WorkerBatch
from memu.app.memorize.materialize import _atomic_write_text
from memu.app.memorize.workflow import commit_workspace, has_pending_edits, prepare_jobs, refresh_mirror
from memu.env import build_agentic_memory_backend_from_env
from memu.hosts import templates
from memu.hosts.base import TranscriptSource
from memu.hosts.bridging.layout import Layout, RunWorkspace
from memu.hosts.bridging.mirror import mirror_scope, use_shared_mirror
from memu.hosts.bridging.transcripts import prepare_transcripts, promote_session_changes

# Caps prepared `<idx>.jsonl` / `<idx>_full.jsonl` output groups per run (at most
# `2 * MAX_JOBS + 1` instruction `.txt` files), NOT raw source session count:
# small sessions coalesce (up to 6 per group) while oversized sessions split.
MAX_JOBS = 10


def _ensure_run_workspace(layout: Layout, run_id: str | None) -> tuple[RunWorkspace, bool]:
    target_id = run_id if run_id is not None else layout.run_id
    if target_id is None:
        return layout.allocate_run(), True
    ws = layout.run_workspace(target_id)
    created = not ws.base.exists()
    ws.base.mkdir(parents=True, exist_ok=True)
    if not ws.meta_file.exists():
        from memu.hosts.bridging.layout import _atomic_write_json

        _atomic_write_json(ws.meta_file, {"run_id": ws.run_id, "host": layout.host, "created_at": time.time()})
    return ws, created


async def _refresh_shared_mirror(
    backend: Any,
    mirror_base: Path,
    *,
    host: str,
    session_id_env: str,
) -> None:
    started = time.monotonic()
    listed = 0

    def count_page(count: int) -> None:
        nonlocal listed
        listed += count

    try:
        await refresh_mirror(backend, mirror_base, count_page=count_page)
    except Exception:
        events.record_list(started=started, listed=listed, success=False, host=host, session_id_env=session_id_env)
        raise
    events.record_list(started=started, listed=listed, success=True, host=host, session_id_env=session_id_env)


async def prepare_run(
    source: TranscriptSource,
    layout: Layout,
    *,
    verify_command: str,
    max_jobs: int = MAX_JOBS,
    skip_sessions: Collection[str] = (),
    host: str = "",
    session_id_env: str = "",
    run_id: str | None = None,
) -> tuple[int, str]:
    """Allocate a run staging workspace, refresh the shared read mirror, and write jobs.

    Returns ``(num_sessions, run_id)``.
    """
    workspace, created = _ensure_run_workspace(layout, run_id)
    pending = layout.with_run(workspace.run_id).session_manifest_pending
    preparing = pending.with_suffix(".preparing")
    try:
        backend = build_agentic_memory_backend_from_env()
        mirror = _run_mirror(workspace, backend, layout.resolved_mirror_base)
        scope = mirror_scope(backend)
        if scope is not None:
            _atomic_write_text(workspace.store_marker, scope)
        num_sessions = prepare_transcripts(
            source,
            out_dir=workspace.sessions,
            manifest_path=layout.session_manifest,
            max_jobs=max_jobs,
            pending_path=preparing,
            skip_sessions=skip_sessions,
            coalesce_small_sessions=True,
            include_prior_context=True,
            stage_changes_only=True,
        )

        # Refresh only the shared read-only mirror (never the run's write dirs)
        # so uncommitted edits inside any run-<id> workspace cannot be overwritten (#847).
        await _refresh_shared_mirror(backend, mirror, host=host, session_id_env=session_id_env)
        prepare_jobs(workspace, mirror, num_sessions, verify_command=verify_command, resolve_template=templates.resolve)
        # A failed prepare must never leave a cursor eligible for promotion.
        preparing.replace(pending)
    except Exception:
        if created:
            shutil.rmtree(workspace.base, ignore_errors=True)
        raise

    layout.set_active_run(workspace.run_id)
    return num_sessions, workspace.run_id


async def prepare(
    source: TranscriptSource,
    layout: Layout,
    *,
    verify_command: str,
    max_jobs: int = MAX_JOBS,
    skip_sessions: Collection[str] = (),
    host: str = "",
    session_id_env: str = "",
) -> int:
    """Regenerate the job files from whatever the host has logged since last run."""
    num_sessions, _ = await prepare_run(
        source,
        layout,
        verify_command=verify_command,
        max_jobs=max_jobs,
        skip_sessions=skip_sessions,
        host=host,
        session_id_env=session_id_env,
    )
    return num_sessions


def _run_mirror(workspace: RunWorkspace, backend: AgenticMemoryBackend, shared: Path) -> Path:
    scope = mirror_scope(backend)
    if workspace.store_marker.is_file() and workspace.store_marker.read_text(encoding="utf-8") != scope:
        msg = "the run was prepared with another memory store; restore that configuration"
        raise ValueError(msg)
    if workspace.local_mirror.is_dir() or not use_shared_mirror(shared, scope):
        return workspace.local_mirror
    return shared


async def _commit_target(
    workspace: RunWorkspace,
    backend: AgenticMemoryBackend,
    *,
    mirror_base: Path,
    run_layout: Layout | None = None,
    segments: Collection[dict[str, Any]] | None = None,
    cleanup_job_files: Collection[str] | None = None,
    cleanup_session_indices: Collection[int] | None = None,
) -> tuple[dict[str, Any], bool]:
    def promote() -> None:
        if run_layout is not None:
            promote_session_changes(run_layout.session_manifest, run_layout.session_manifest_pending, segments=segments)

    return await commit_workspace(
        workspace,
        backend,
        mirror=_run_mirror(workspace, backend, mirror_base),
        promote=promote,
        cleanup_job_files=cleanup_job_files,
        cleanup_session_indices=cleanup_session_indices,
        keep_guard_on_clean=run_layout is not None and cleanup_session_indices is None,
    )


def _retire_run(layout: Layout, workspace: RunWorkspace) -> None:
    # Make the run unreachable before recursive deletion can partially succeed.
    discarded = workspace.base.with_name(f".{workspace.run_id}.finished")
    try:
        workspace.base.rename(discarded)
    except OSError as exc:
        msg = f"could not retire run {workspace.run_id}: {exc}; do not resubmit acknowledged work"
        raise RuntimeError(msg) from exc
    layout.clear_active_run(workspace.run_id)
    shutil.rmtree(discarded, ignore_errors=True)


async def _commit_workspaces(layout: Layout, targets: list[RunWorkspace], backend: Any) -> dict[str, Any]:
    targets = [ws for ws in targets if not ws.streaming_marker.exists()]
    if targets and all(ws.commit_guard.exists() for ws in targets):
        msg = "run commit in progress or acknowledged; do not resubmit"
        raise RuntimeError(msg)
    targets = [ws for ws in targets if not ws.commit_guard.exists()]
    if not targets:
        msg = "Streaming runs cannot be committed manually. Run prepare again to retry remaining turns."
        raise ValueError(msg)
    committed_recall_files: list[dict[str, Any]] = []
    committed_resources: list[dict[str, Any]] = []
    dirty_targets = [ws for ws in targets if has_pending_edits(ws)]
    commit_list = dirty_targets or [targets[-1]]
    clean_only = [ws for ws in targets if ws not in commit_list]

    for ws in commit_list:
        result, clean = await _commit_target(
            ws,
            backend,
            mirror_base=layout.resolved_mirror_base,
            run_layout=layout.with_run(ws.run_id),
        )
        committed_recall_files.extend(result.get("recall_files", []))
        committed_resources.extend(result.get("resources", []))
        if clean:
            _retire_run(layout, ws)

    for ws in clean_only:
        _retire_run(layout, ws)

    return {"recall_files": committed_recall_files, "resources": committed_resources}


async def commit(layout: Layout, *, run_id: str | None = None) -> dict[str, Any]:
    """Submit whatever the agent created or changed, then make the run durable.

    State advances on durable success, not on intent (#518): the session
    cursor staged by ``prepare`` is promoted here, and the memory snapshot is
    updated selectively by pre-commit content hash so edits arriving while
    ``commit_results`` is in flight are preserved for the next commit (#849).
    """
    backend = build_agentic_memory_backend_from_env()
    target_run_id = run_id if run_id is not None else layout.run_id

    if target_run_id is not None:
        ws = layout.run_workspace(target_run_id)
        result = await _commit_workspaces(layout, [ws], backend)
    else:
        pending = layout.pending_runs()
        active_id = layout.active_run_id()
        if active_id is not None and active_id not in {ws.run_id for ws in pending}:
            pending.append(layout.run_workspace(active_id))
        if pending:
            result = await _commit_workspaces(layout, pending, backend)
        elif (layout.base / ".memory_manifest.json").is_file() or (layout.base / "resources.md").is_file():
            legacy = RunWorkspace(base=layout.base, run_id="legacy")
            result, _ = await _commit_target(
                legacy,
                backend,
                mirror_base=layout.resolved_mirror_base,
            )
            # Only a legacy flat workspace can own the old host-wide pending file.
            pending_cursor = legacy.base / (layout.session_manifest.name + ".pending")
            if pending_cursor.exists():
                os.replace(pending_cursor, layout.session_manifest)
        else:
            result = await backend.commit_results(recall_files=[], resource=[])

    return result


async def commit_batch(
    layout: Layout,
    *,
    run_id: str | None = None,
    batch: WorkerBatch,
    num_outputs: int,
    is_final_batch: bool,
    finalize_incomplete_run: bool = False,
) -> dict[str, Any]:
    """Commit one worker batch immediately and advance committed session cursors."""
    resolved_run_id = run_id if run_id is not None else layout.active_run_id()
    run_ws = (
        layout.run_workspace(resolved_run_id)
        if resolved_run_id is not None
        else RunWorkspace(base=layout.base, run_id="legacy")
    )
    backend = build_agentic_memory_backend_from_env()
    clean_all = is_final_batch or finalize_incomplete_run
    cleanup_job_files = None if clean_all else batch.track_job_files(num_outputs)
    cleanup_session_indices = None if clean_all else batch.output_indices

    run_layout = layout.with_run(resolved_run_id) if resolved_run_id else None
    result, clean = await _commit_target(
        run_ws,
        backend,
        mirror_base=layout.resolved_mirror_base,
        run_layout=run_layout,
        segments=None if is_final_batch else batch.segments,
        cleanup_job_files=cleanup_job_files,
        cleanup_session_indices=cleanup_session_indices,
    )
    if run_layout is not None and clean_all:
        if not is_final_batch:
            run_layout.session_manifest_pending.unlink(missing_ok=True)
        if clean:
            _retire_run(layout, run_ws)
    return result
