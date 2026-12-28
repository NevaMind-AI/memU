from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from memu.agentic_backend import AgenticMemoryBackend
from memu.app.memorize.input import MemorizeInput
from memu.app.memorize.materialize import (
    MaterializedConversation,
    _atomic_write_text,
    materialize_memorize_inputs,
)
from memu.hosts import templates
from memu.hosts.bridging.instructions import MEMORY_JOB_TEMPLATE, SKILL_JOB_TEMPLATE, prepare_instruction_jobs
from memu.hosts.bridging.layout import TRACK_DIRS
from memu.hosts.bridging.manifest import diff_tracked, hash_file, load_manifest, save_manifest, snapshot_tracked
from memu.hosts.bridging.recall_files import finalize_recall_file, read_recall_file, write_recall_file
from memu.hosts.bridging.resources import RESOURCE_JOB_TEMPLATE, prepare_resource_job, read_resources


@dataclass(frozen=True)
class MemorizeWorkspace:
    """The developer-owned working tree for one evolving run at a time."""

    base: Path

    @property
    def input(self) -> Path:
        return self.base / "input"

    @property
    def jobs(self) -> Path:
        return self.base / "jobs"

    @property
    def memory(self) -> Path:
        return self.base / TRACK_DIRS["memory"]

    @property
    def skill(self) -> Path:
        return self.base / TRACK_DIRS["skill"]

    @property
    def manifest(self) -> Path:
        return self.base / ".memorize_manifest.json"

    @property
    def active_run(self) -> Path:
        return self.base / ".memorize_run.json"

    @property
    def resource_log(self) -> Path:
        return self.base / ".resource.tmp"

    @property
    def resources(self) -> Path:
        return self.base / "resources.md"

    @property
    def track_dirs(self) -> list[str]:
        return list(TRACK_DIRS.values())


@dataclass(frozen=True, init=False)
class PreparedMemorizeRun:
    """The prepared inputs and jobs an external agent must process."""

    transcripts: list[MaterializedConversation]
    jobs: list[Path]

    def __init__(self, transcript: MaterializedConversation | list[MaterializedConversation], jobs: list[Path]) -> None:
        transcripts = [transcript] if isinstance(transcript, MaterializedConversation) else transcript
        if not transcripts:
            msg = "at least one transcript is required"
            raise ValueError(msg)
        object.__setattr__(self, "transcripts", transcripts)
        object.__setattr__(self, "jobs", jobs)

    @property
    def transcript(self) -> MaterializedConversation:
        """The first transcript, retained for single-session callers."""
        return self.transcripts[0]


def _numeric_path_key(path: Path) -> int:
    return int(path.stem)


def _selected_track_dirs(workspace: MemorizeWorkspace, selection: str) -> list[str]:
    if selection == "memory":
        return [TRACK_DIRS["memory"]]
    if selection == "all":
        return workspace.track_dirs
    msg = f"unknown evolve selection: {selection!r}"
    raise ValueError(msg)


async def _mirror_recall_files(
    backend: AgenticMemoryBackend, workspace: MemorizeWorkspace, *, only: Literal["memory"] | None = None
) -> None:
    cursor: str | None = None
    while True:
        result = await backend.list_all_recall_files(cursor=cursor)
        for recall_file in result["recall_files"]:
            if only is not None and recall_file.get("track") != only:
                continue
            subdir = TRACK_DIRS.get(recall_file.get("track"))
            if subdir is not None:
                write_recall_file(workspace.base, subdir, recall_file)
        cursor = result.get("next_cursor")
        if not cursor:
            return


def _run_database(db: str) -> str | None:
    """Anchor SQLite paths at prepare time. Never copy connection credentials into a run."""
    if db in {":memory:", "inmemory", "sqlite://", "sqlite:///:memory:"}:
        return db
    if db.startswith("sqlite:///"):
        path = db.removeprefix("sqlite:///")
        if path.startswith("file:") or "?" in path:
            return None
        return f"sqlite:///{Path(path).absolute()}"
    if "://" in db:
        return None
    return str(Path(db).expanduser().absolute())


async def prepare_memorize(
    memorize_input: list[MemorizeInput] | MemorizeInput,
    workspace: MemorizeWorkspace,
    backend: AgenticMemoryBackend,
    *,
    verify_command: str,
    local_database: str | None = None,
    only: Literal["memory"] | None = None,
) -> PreparedMemorizeRun:
    """Prepare one batch of developer sessions for external self-evolve work."""

    if only is not None and only != "memory":
        msg = "only must be 'memory' or None"
        raise ValueError(msg)
    memorize_inputs = [memorize_input] if isinstance(memorize_input, MemorizeInput) else memorize_input
    if not memorize_inputs:
        msg = "at least one memorize input is required"
        raise ValueError(msg)
    if workspace.active_run.exists():
        msg = "memorize workspace already has an active run"
        raise RuntimeError(msg)

    workspace.base.mkdir(parents=True, exist_ok=True)
    transcripts = materialize_memorize_inputs(memorize_inputs, workspace.input)
    await _mirror_recall_files(backend, workspace, only=only)
    track_dirs = _selected_track_dirs(workspace, only or "all")
    snapshot_tracked(workspace.base, track_dirs, workspace.manifest)

    if only is None:
        workspace.resource_log.unlink(missing_ok=True)
        workspace.resources.unlink(missing_ok=True)
    num_sessions = len(memorize_inputs)
    prepare_instruction_jobs(
        job_dir=workspace.jobs,
        session_dir=workspace.input,
        memory_dir=workspace.memory,
        skill_dir=workspace.skill,
        resource_log=workspace.resource_log,
        num_sessions=num_sessions,
        memory_template=templates.resolve(templates.MEMORY_JOB, MEMORY_JOB_TEMPLATE),
        skill_template=templates.resolve(templates.SKILL_JOB, SKILL_JOB_TEMPLATE) if only is None else None,
    )
    if only is None:
        prepare_resource_job(
            job_dir=workspace.jobs,
            verify_command=verify_command,
            resource_file=workspace.resources,
            job_index=num_sessions * 2 + 1,
            template=templates.resolve(templates.RESOURCE_JOB, RESOURCE_JOB_TEMPLATE),
        )

    marker: dict[str, str | None] = {
        "schema_version": memorize_inputs[0].schema_version,
        "evolve_selection": only or "all",
    }
    if local_database is not None:
        # A null value requires --db again. An absent key keeps the usual CLI defaults.
        marker["local_database"] = _run_database(local_database)
    _atomic_write_text(workspace.active_run, json.dumps(marker, separators=(",", ":")) + "\n")
    jobs = sorted(workspace.jobs.glob("*.txt"), key=_numeric_path_key)
    return PreparedMemorizeRun(transcript=transcripts, jobs=jobs)


def _finalize_memorize_manifest(
    workspace: MemorizeWorkspace,
    changed: list[Path],
    recall_files: list[dict[str, Any]],
    submitted_hashes: list[str],
    track_dirs: list[str],
) -> None:
    new_manifest = {
        key: value for key, value in load_manifest(workspace.manifest).items() if (workspace.base / key).is_file()
    }
    modified_mid_commit = False
    for path, recall_file, pre_hash in zip(changed, recall_files, submitted_hashes, strict=True):
        key = path.relative_to(workspace.base).as_posix()
        if path.is_file() and hash_file(path) == pre_hash:
            finalize_recall_file(path, recall_file)
            if path.is_file():
                new_manifest[key] = hash_file(path)
            else:
                new_manifest.pop(key, None)
        else:
            modified_mid_commit = True
            new_manifest.pop(key, None)
    if modified_mid_commit:
        save_manifest(workspace.manifest, new_manifest)
    else:
        snapshot_tracked(workspace.base, track_dirs, workspace.manifest)


async def commit_memorize(workspace: MemorizeWorkspace, backend: AgenticMemoryBackend) -> dict[str, Any]:
    """Commit one prepared developer run and clear its ephemeral artifacts."""

    if not workspace.active_run.is_file():
        msg = "memorize workspace has no active run"
        raise RuntimeError(msg)
    marker = json.loads(workspace.active_run.read_text(encoding="utf-8"))
    if marker.get("status") == "committed":
        msg = "memorize run already committed; do not resubmit; discard the stopped run"
        raise RuntimeError(msg)

    # Old runs predate selection and retain their full commit behavior.
    selection = marker.get("evolve_selection", "all")
    track_dirs = _selected_track_dirs(workspace, selection)
    subdir_track = {subdir: track for track, subdir in TRACK_DIRS.items()}
    changed = diff_tracked(workspace.base, track_dirs, workspace.manifest)
    recall_files = [read_recall_file(path, subdir_track[path.relative_to(workspace.base).parts[0]]) for path in changed]
    submitted_hashes = [hash_file(path) for path in changed]
    submitted_resources_hash = (
        hash_file(workspace.resources) if selection == "all" and workspace.resources.is_file() else None
    )
    resources = read_resources(workspace.resources) if selection == "all" else []
    result = await backend.commit_results(recall_files=recall_files, resource=resources)

    # Persist the acknowledgement before cleanup can fail and leave a retryable run.
    # This does not cover an ambiguous backend failure or a crash before this write.
    marker["status"] = "committed"
    try:
        _atomic_write_text(workspace.active_run, json.dumps(marker, separators=(",", ":")) + "\n")
    except OSError as exc:
        msg = (
            f"memorize run committed, but could not persist its committed status at {workspace.base}: {exc}; "
            "do not resubmit; discard the stopped run"
        )
        raise RuntimeError(msg) from exc

    try:
        _finalize_memorize_manifest(workspace, changed, recall_files, submitted_hashes, track_dirs)
        for stale in workspace.jobs.glob("*.txt"):
            stale.unlink()
        for stale in workspace.input.glob("*.jsonl"):
            stale.unlink()
        if selection == "all":
            workspace.resource_log.unlink(missing_ok=True)
        if (
            submitted_resources_hash is not None
            and workspace.resources.is_file()
            and hash_file(workspace.resources) == submitted_resources_hash
        ):
            workspace.resources.unlink(missing_ok=True)
        workspace.active_run.unlink()
    except OSError as exc:
        msg = (
            f"memorize run committed, but cleanup failed at {workspace.base}: {exc}; "
            "do not resubmit; discard the stopped run"
        )
        raise RuntimeError(msg) from exc
    return result
