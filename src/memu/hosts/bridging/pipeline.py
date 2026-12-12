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
from memu.env import build_agentic_memory_backend_from_env
from memu.hosts import templates
from memu.hosts.base import TranscriptSource
from memu.hosts.bridging.batching import WorkerBatch
from memu.hosts.bridging.instructions import MEMORY_JOB_TEMPLATE, SKILL_JOB_TEMPLATE, prepare_instruction_jobs
from memu.hosts.bridging.layout import TRACK_DIRS, Layout, RunWorkspace, _atomic_write_json
from memu.hosts.bridging.manifest import diff_tracked, hash_file, load_manifest, save_manifest, snapshot_tracked
from memu.hosts.bridging.recall_files import (
    finalize_recall_file,
    prune_recall_mirror,
    read_recall_file,
    write_recall_file,
)
from memu.hosts.bridging.resources import RESOURCE_JOB_TEMPLATE, prepare_resource_job, read_resources
from memu.hosts.bridging.transcripts import prepare_transcripts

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
    cursor: str | None = None
    kept: set[Path] = set()
    try:
        for subdir in TRACK_DIRS.values():
            (mirror_base / subdir).mkdir(parents=True, exist_ok=True)
        while True:
            result = await backend.list_all_recall_files(cursor=cursor)
            page = result["recall_files"]
            listed += len(page)
            for recall_file in page:
                target_subdir = TRACK_DIRS.get(recall_file.get("track"))
                if target_subdir is None:
                    continue
                written = write_recall_file(mirror_base, target_subdir, recall_file)
                if written is not None:
                    kept.add(written)
            cursor = result.get("next_cursor")
            if not cursor:
                break
        prune_recall_mirror(mirror_base, kept)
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
    try:
        num_sessions = prepare_transcripts(
            source,
            out_dir=workspace.sessions,
            manifest_path=layout.session_manifest,
            max_jobs=max_jobs,
            pending_path=layout.session_manifest_pending,
            skip_sessions=skip_sessions,
            coalesce_small_sessions=True,
            include_prior_context=True,
        )

        # Refresh only the shared read-only mirror (never the run's write dirs)
        # so uncommitted edits inside any run-<id> workspace cannot be overwritten (#847).
        backend = build_agentic_memory_backend_from_env()
        await _refresh_shared_mirror(
            backend,
            layout.resolved_mirror_base,
            host=host,
            session_id_env=session_id_env,
        )

        for subdir in workspace.track_dirs:
            (workspace.base / subdir).mkdir(parents=True, exist_ok=True)
        if not workspace.memory_manifest.exists():
            snapshot_tracked(workspace.base, workspace.track_dirs, workspace.memory_manifest)

        workspace.resource_log.unlink(missing_ok=True)
        workspace.resources.unlink(missing_ok=True)

        prepare_instruction_jobs(
            job_dir=workspace.jobs,
            session_dir=workspace.sessions,
            memory_dir=workspace.memory,
            skill_dir=workspace.skill,
            resource_log=workspace.resource_log,
            num_sessions=num_sessions,
            read_memory_dir=layout.mirror_memory,
            read_skill_dir=layout.mirror_skill,
            memory_template=templates.resolve(templates.MEMORY_JOB, MEMORY_JOB_TEMPLATE),
            skill_template=templates.resolve(templates.SKILL_JOB, SKILL_JOB_TEMPLATE),
        )
        if num_sessions:
            prepare_resource_job(
                job_dir=workspace.jobs,
                verify_command=verify_command,
                resource_file=workspace.resources,
                job_index=2 * num_sessions + 1,
                template=templates.resolve(templates.RESOURCE_JOB, RESOURCE_JOB_TEMPLATE),
            )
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


def _workspace_has_pending_edits(
    base_dir: Path, track_dirs: list[str], manifest_path: Path, resources_path: Path
) -> bool:
    if diff_tracked(base_dir, track_dirs, manifest_path):
        return True
    return bool(read_resources(resources_path))


def _update_mirror_after_commit(
    mirror_base: Path,
    submitted: list[dict[str, Any]],
    result: dict[str, Any],
) -> None:
    returned_by_key = {
        (rf.get("track"), rf.get("name")): rf
        for rf in result.get("recall_files", [])
        if isinstance(rf, dict) and rf.get("track") and rf.get("name")
    }
    for recall_file in submitted:
        target = returned_by_key.get((recall_file.get("track"), recall_file.get("name")), recall_file)
        subdir = TRACK_DIRS.get(target.get("track") or "")
        if subdir is not None:
            write_recall_file(mirror_base, subdir, target)


def _finalize_and_update_manifest(
    base_dir: Path,
    track_dirs: list[str],
    manifest_path: Path,
    changed: list[Path],
    recall_files: list[dict[str, Any]],
    submitted_hashes: list[str],
) -> None:
    new_manifest = {key: value for key, value in load_manifest(manifest_path).items() if (base_dir / key).is_file()}
    for path, recall_file, pre_hash in zip(changed, recall_files, submitted_hashes, strict=True):
        key = path.relative_to(base_dir).as_posix()
        if path.is_file() and hash_file(path) == pre_hash:
            finalize_recall_file(path, recall_file)
            if path.is_file():
                new_manifest[key] = hash_file(path)
            else:
                new_manifest.pop(key, None)
        else:
            # File changed mid-commit (#849): preserve the newer bytes on disk and
            # leave it unmarked so the next commit picks it up.
            new_manifest.pop(key, None)
    # Also ensure track dirs without manifest won't fail on reload later.
    _ = track_dirs
    save_manifest(manifest_path, new_manifest)


def _cleanup_working_files(
    *,
    jobs_dir: Path,
    sessions_dir: Path,
    resource_log: Path,
    resources_path: Path,
    submitted_resources_hash: str | None,
    cleanup_job_files: Collection[str] | None,
    cleanup_session_indices: Collection[int] | None,
) -> None:
    if cleanup_job_files is None:
        for stale in jobs_dir.glob("*.txt"):
            stale.unlink()
    else:
        for name in cleanup_job_files:
            (jobs_dir / name).unlink(missing_ok=True)

    if cleanup_session_indices is None:
        for stale in sessions_dir.glob("*.jsonl"):
            stale.unlink()
        (sessions_dir / ".windows.json").unlink(missing_ok=True)
    else:
        for idx in cleanup_session_indices:
            (sessions_dir / f"{idx}.jsonl").unlink(missing_ok=True)
            (sessions_dir / f"{idx}_full.jsonl").unlink(missing_ok=True)

    resource_log.unlink(missing_ok=True)
    if (
        resources_path.is_file()
        and submitted_resources_hash is not None
        and hash_file(resources_path) == submitted_resources_hash
    ):
        resources_path.unlink(missing_ok=True)


async def _commit_target(
    *,
    base_dir: Path,
    jobs_dir: Path,
    sessions_dir: Path,
    manifest_path: Path,
    resource_log: Path,
    resources_path: Path,
    track_dirs: list[str],
    mirror_base: Path,
    backend: Any,
    cleanup_dir: bool,
    cleanup_job_files: Collection[str] | None = None,
    cleanup_session_indices: Collection[int] | None = None,
) -> tuple[dict[str, Any], bool]:
    subdir_track = {subdir: track for track, subdir in TRACK_DIRS.items()}
    changed = diff_tracked(base_dir, track_dirs, manifest_path)
    recall_files = [read_recall_file(path, subdir_track[path.relative_to(base_dir).parts[0]]) for path in changed]
    submitted_hashes = [hash_file(path) for path in changed]
    submitted_resources_hash = hash_file(resources_path) if resources_path.is_file() else None
    resources = read_resources(resources_path)

    result: dict[str, Any] = await backend.commit_results(recall_files=recall_files, resource=resources)

    if base_dir.resolve() != mirror_base.resolve():
        _update_mirror_after_commit(mirror_base, recall_files, result)
    _finalize_and_update_manifest(base_dir, track_dirs, manifest_path, changed, recall_files, submitted_hashes)

    _cleanup_working_files(
        jobs_dir=jobs_dir,
        sessions_dir=sessions_dir,
        resource_log=resource_log,
        resources_path=resources_path,
        submitted_resources_hash=submitted_resources_hash,
        cleanup_job_files=cleanup_job_files,
        cleanup_session_indices=cleanup_session_indices,
    )

    still_dirty = bool(diff_tracked(base_dir, track_dirs, manifest_path)) or resources_path.is_file()
    cleaned = False
    if cleanup_dir and not still_dirty:
        shutil.rmtree(base_dir, ignore_errors=True)
        cleaned = True
    return result, cleaned


async def _commit_workspaces(layout: Layout, targets: list[RunWorkspace], backend: Any) -> dict[str, Any]:
    committed_recall_files: list[dict[str, Any]] = []
    committed_resources: list[dict[str, Any]] = []
    dirty_targets = [
        ws for ws in targets if _workspace_has_pending_edits(ws.base, ws.track_dirs, ws.memory_manifest, ws.resources)
    ]
    commit_list = dirty_targets or [targets[-1]]
    clean_only = [ws for ws in targets if ws not in commit_list]

    for ws in commit_list:
        result, cleaned = await _commit_target(
            base_dir=ws.base,
            jobs_dir=ws.jobs,
            sessions_dir=ws.sessions,
            manifest_path=ws.memory_manifest,
            resource_log=ws.resource_log,
            resources_path=ws.resources,
            track_dirs=ws.track_dirs,
            mirror_base=layout.resolved_mirror_base,
            backend=backend,
            cleanup_dir=True,
        )
        committed_recall_files.extend(result.get("recall_files", []))
        committed_resources.extend(result.get("resources", []))
        if cleaned:
            layout.clear_active_run(ws.run_id)

    for ws in clean_only:
        shutil.rmtree(ws.base, ignore_errors=True)
        layout.clear_active_run(ws.run_id)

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
                base_dir=legacy.base,
                jobs_dir=legacy.jobs,
                sessions_dir=legacy.sessions,
                manifest_path=legacy.memory_manifest,
                resource_log=legacy.resource_log,
                resources_path=legacy.resources,
                track_dirs=legacy.track_dirs,
                mirror_base=layout.resolved_mirror_base,
                backend=backend,
                cleanup_dir=False,
            )
        else:
            result = await backend.commit_results(recall_files=[], resource=[])

    pending_cursor = layout.session_manifest_pending
    if pending_cursor.exists():
        os.replace(pending_cursor, layout.session_manifest)
    return result


def _promote_batch_cursors(layout: Layout, segments: Collection[dict[str, Any]]) -> None:
    if not segments:
        return
    try:
        import json

        manifest: dict[str, Any] = (
            json.loads(layout.session_manifest.read_text(encoding="utf-8")) if layout.session_manifest.exists() else {}
        )
    except (OSError, ValueError):
        manifest = {}
    if not isinstance(manifest, dict):
        manifest = {}

    changed = False
    for seg in segments:
        key = seg.get("key")
        cursor = seg.get("cursor")
        if not isinstance(key, str) or not isinstance(cursor, dict):
            continue
        prev = manifest.get(key)
        same_gen = not (isinstance(prev, dict) and prev.get("generation") != cursor.get("generation"))
        if isinstance(prev, dict) and same_gen:
            prev_lines = prev.get("lines")
            next_lines = cursor.get("lines")
            if isinstance(prev_lines, int) and isinstance(next_lines, int) and next_lines < prev_lines:
                continue
        manifest[key] = cursor
        changed = True

    if changed:
        _atomic_write_json(layout.session_manifest, manifest)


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
    cleanup_job_files = (
        None
        if clean_all
        else [
            *[f"{idx}.txt" for idx in batch.output_indices],
            *[f"{num_outputs + idx}.txt" for idx in batch.output_indices],
        ]
    )
    cleanup_session_indices = None if clean_all else batch.output_indices

    result, cleaned = await _commit_target(
        base_dir=run_ws.base,
        jobs_dir=run_ws.jobs,
        sessions_dir=run_ws.sessions,
        manifest_path=run_ws.memory_manifest,
        resource_log=run_ws.resource_log,
        resources_path=run_ws.resources,
        track_dirs=run_ws.track_dirs,
        mirror_base=layout.resolved_mirror_base,
        backend=backend,
        cleanup_dir=clean_all and resolved_run_id is not None,
        cleanup_job_files=cleanup_job_files,
        cleanup_session_indices=cleanup_session_indices,
    )
    _promote_batch_cursors(layout, batch.segments)

    if is_final_batch:
        pending_cursor = layout.session_manifest_pending
        if pending_cursor.exists():
            os.replace(pending_cursor, layout.session_manifest)
    elif finalize_incomplete_run:
        layout.session_manifest_pending.unlink(missing_ok=True)

    if cleaned:
        layout.clear_active_run(run_ws.run_id)
    return result
