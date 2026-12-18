"""Filesystem and backend steps shared by Developer and Host Memorize."""

from __future__ import annotations

from collections.abc import Callable, Collection
from pathlib import Path
from typing import Any

from memu.agentic_backend import AgenticMemoryBackend
from memu.app.memorize.instructions import MEMORY_JOB_TEMPLATE, SKILL_JOB_TEMPLATE, prepare_instruction_jobs
from memu.app.memorize.manifest import diff_tracked, hash_file, load_manifest, save_manifest, snapshot_tracked
from memu.app.memorize.recall_files import (
    finalize_recall_file,
    prune_recall_mirror,
    read_recall_file,
    write_recall_file,
)
from memu.app.memorize.resources import RESOURCE_JOB_TEMPLATE, prepare_resource_job, read_resources
from memu.app.memorize.workspace import TRACK_DIRS, Workspace


async def refresh_mirror(
    backend: AgenticMemoryBackend,
    mirror: Path,
    *,
    where: dict[str, Any] | None = None,
    count_page: Callable[[int], None] | None = None,
) -> None:
    """Populate only the read mirror from a single backend and scope."""
    kept: set[Path] = set()
    for track_dir in TRACK_DIRS.values():
        (mirror / track_dir).mkdir(parents=True, exist_ok=True)
    cursor: str | None = None
    while True:
        page = (
            await backend.list_all_recall_files(cursor=cursor)
            if where is None
            else await backend.list_all_recall_files(where=where, cursor=cursor)
        )
        if count_page is not None:
            count_page(len(page["recall_files"]))
        for recall_file in page["recall_files"]:
            subdir = TRACK_DIRS.get(recall_file.get("track"))
            if subdir is not None and (written := write_recall_file(mirror, subdir, recall_file)) is not None:
                kept.add(written)
        cursor = page.get("next_cursor")
        if not cursor:
            break
    prune_recall_mirror(mirror, kept)


def prepare_jobs(
    workspace: Workspace,
    mirror: Path,
    num_outputs: int,
    *,
    verify_command: str,
    resolve_template: Callable[[str, str], str],
) -> None:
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
        num_sessions=num_outputs,
        read_memory_dir=mirror / TRACK_DIRS["memory"],
        read_skill_dir=mirror / TRACK_DIRS["skill"],
        memory_template=resolve_template("memory-job", MEMORY_JOB_TEMPLATE),
        skill_template=resolve_template("skill-job", SKILL_JOB_TEMPLATE),
    )
    if num_outputs:
        prepare_resource_job(
            job_dir=workspace.jobs,
            verify_command=verify_command,
            resource_file=workspace.resources,
            job_index=2 * num_outputs + 1,
            template=resolve_template("resource-job", RESOURCE_JOB_TEMPLATE),
        )


def has_pending_edits(workspace: Workspace) -> bool:
    return (
        bool(diff_tracked(workspace.base, workspace.track_dirs, workspace.memory_manifest))
        or workspace.resources.is_file()
    )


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


async def commit_workspace(
    workspace: Workspace,
    backend: AgenticMemoryBackend,
    *,
    mirror: Path | None = None,
    user: dict[str, Any] | None = None,
    acknowledge: Callable[[], None] | None = None,
    promote: Callable[[], None] | None = None,
    cleanup_job_files: Collection[str] | None = None,
    cleanup_session_indices: Collection[int] | None = None,
    keep_guard_on_clean: bool = False,
) -> tuple[dict[str, Any], bool]:
    """Submit staged changes, then finalize only the bytes the backend confirmed."""
    try:
        workspace.commit_guard.touch(exist_ok=False)
    except FileExistsError as exc:
        msg = f"commit already in progress or acknowledged at {workspace.base}; do not resubmit"
        raise RuntimeError(msg) from exc
    try:
        subdir_track = {subdir: track for track, subdir in TRACK_DIRS.items()}
        changed = diff_tracked(workspace.base, workspace.track_dirs, workspace.memory_manifest)
        submitted_hashes = [hash_file(path) for path in changed]
        recall_files = [
            read_recall_file(path, subdir_track[path.relative_to(workspace.base).parts[0]]) for path in changed
        ]
        resource_hash = hash_file(workspace.resources) if workspace.resources.is_file() else None
        resources = read_resources(workspace.resources)
        result = (
            await backend.commit_results(recall_files=recall_files, resource=resources)
            if user is None
            else await backend.commit_results(recall_files=recall_files, resource=resources, user=user)
        )
    except Exception:
        workspace.commit_guard.unlink()
        raise

    # Leave the guard on every post-acknowledgement failure, including a failed
    # marker write. A process interrupted during the backend call also stops here.
    if acknowledge is not None:
        acknowledge()
    try:
        if mirror is not None and workspace.base.resolve() != mirror.resolve():
            _update_mirror_after_commit(mirror, recall_files, result)
        _finalize_and_update_manifest(
            workspace.base, workspace.memory_manifest, changed, recall_files, submitted_hashes
        )
        if promote is not None:
            promote()
        _cleanup_working_files(
            jobs_dir=workspace.jobs,
            sessions_dir=workspace.sessions,
            resource_log=workspace.resource_log,
            resources_path=workspace.resources,
            submitted_resources_hash=resource_hash,
            cleanup_job_files=cleanup_job_files,
            cleanup_session_indices=cleanup_session_indices,
        )
        clean = not has_pending_edits(workspace)
        if not clean or not keep_guard_on_clean:
            workspace.commit_guard.unlink()
    except OSError as exc:
        msg = f"memorize run committed, but cleanup failed at {workspace.base}: {exc}; do not resubmit"
        raise RuntimeError(msg) from exc
    return result, clean
