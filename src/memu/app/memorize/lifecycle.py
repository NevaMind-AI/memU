from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from memu.agentic_backend import AgenticMemoryBackend
from memu.app.memorize.batching import WorkerBatch, plan_worker_batches
from memu.app.memorize.input import MemorizeInput
from memu.app.memorize.manifest import diff_tracked, load_manifest
from memu.app.memorize.materialize import MaterializedConversation, _atomic_write_text, materialize_memorize_inputs
from memu.app.memorize.recall_files import prune_recall_mirror
from memu.app.memorize.workflow import commit_workspace, prepare_jobs, refresh_mirror
from memu.app.memorize.workspace import Workspace
from memu.hosts import templates


@dataclass(frozen=True)
class MemorizeWorkspace(Workspace):
    """The developer-owned working tree for one evolving run at a time."""

    @property
    def input(self) -> Path:
        return self.base / "input"

    @property
    def sessions(self) -> Path:
        return self.input

    @property
    def mirror(self) -> Path:
        return self.base / "mirror"

    @property
    def manifest(self) -> Path:
        return self.base / ".memorize_manifest.json"

    @property
    def memory_manifest(self) -> Path:
        return self.manifest

    @property
    def active_run(self) -> Path:
        return self.base / ".memorize_run.json"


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


def plan_memorize_batches(prepared: PreparedMemorizeRun) -> list[WorkerBatch]:
    """Plan sequential, independently confirmable batches for an external executor."""
    return plan_worker_batches(
        prepared.transcript.memory_path.parent, prepared.jobs[0].parent, len(prepared.transcripts)
    )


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
    user: dict[str, Any] | None = None,
    resolve_template: Callable[[str, str], str] | None = None,
    windowed: bool = False,
) -> PreparedMemorizeRun:
    """Prepare one batch of developer sessions for external self-evolve work."""

    memorize_inputs = [memorize_input] if isinstance(memorize_input, MemorizeInput) else memorize_input
    if not memorize_inputs:
        msg = "at least one memorize input is required"
        raise ValueError(msg)
    if user is not None and any("__" in field for field in user):
        msg = "memorize user scope accepts exact fields, not filter operators"
        raise ValueError(msg)
    workspace.base.mkdir(parents=True, exist_ok=True)
    preparing = workspace.base / ".memorize_preparing"
    try:
        preparing.touch(exist_ok=False)
    except FileExistsError as exc:
        msg = "memorize workspace already has a prepare in progress"
        raise RuntimeError(msg) from exc
    try:
        if workspace.active_run.exists() or workspace.commit_guard.exists():
            msg = "memorize workspace already has an active run"
            raise RuntimeError(msg)
        # Reuse of a completed API workspace is supported, but its previously
        # acknowledged files must not become another run's staged versions.
        if diff_tracked(workspace.base, workspace.track_dirs, workspace.manifest) or workspace.resources.exists():
            msg = "memorize workspace contains uncommitted files; use a new workspace"
            raise RuntimeError(msg)
        for key in load_manifest(workspace.manifest):
            relative = Path(key)
            path = workspace.base / relative
            if (
                len(relative.parts) > 1
                and relative.parts[0] in workspace.track_dirs
                and path.is_file()
                and path.resolve().is_relative_to(workspace.base.resolve())
            ):
                path.unlink()
        workspace.manifest.unlink(missing_ok=True)
        # Always rebuild the run-local mirror; a failed previous prepare or another
        # backend/scope must not seed this run's inputs.
        prune_recall_mirror(workspace.mirror, set())
        transcripts = materialize_memorize_inputs(memorize_inputs, workspace.input, windowed=windowed)
        await refresh_mirror(backend, workspace.mirror, where=user)
        prepare_jobs(
            workspace,
            workspace.mirror,
            len(transcripts),
            verify_command=verify_command,
            resolve_template=resolve_template or templates.resolve,
        )

        marker: dict[str, Any] = {"schema_version": memorize_inputs[0].schema_version}
        if user is not None:
            marker["user"] = user
        if local_database is not None:
            # A null value requires --db again. An absent key keeps the usual CLI defaults.
            marker["local_database"] = _run_database(local_database)
        _atomic_write_text(workspace.active_run, json.dumps(marker, separators=(",", ":")) + "\n")
        jobs = [workspace.jobs / f"{idx}.txt" for idx in range(1, 2 * len(transcripts) + 2)]
        return PreparedMemorizeRun(transcript=transcripts, jobs=jobs)
    finally:
        preparing.unlink()


async def commit_memorize(workspace: MemorizeWorkspace, backend: AgenticMemoryBackend) -> dict[str, Any]:
    """Commit one prepared developer run and clear its ephemeral artifacts."""
    return await _commit_memorize(workspace, backend)


async def commit_memorize_batch(
    workspace: MemorizeWorkspace,
    backend: AgenticMemoryBackend,
    *,
    batch: WorkerBatch,
    num_outputs: int,
    is_final_batch: bool,
) -> dict[str, Any]:
    """Confirm one executed batch; the caller runs batches in order."""
    return await _commit_memorize(workspace, backend, batch=None if is_final_batch else batch, num_outputs=num_outputs)


async def _commit_memorize(
    workspace: MemorizeWorkspace,
    backend: AgenticMemoryBackend,
    *,
    batch: WorkerBatch | None = None,
    num_outputs: int = 0,
) -> dict[str, Any]:
    if not workspace.active_run.is_file():
        msg = "memorize workspace has no active run"
        raise RuntimeError(msg)
    marker = json.loads(workspace.active_run.read_text(encoding="utf-8"))
    if marker.get("status") == "committed":
        msg = "memorize run already committed; do not resubmit; discard the stopped run"
        raise RuntimeError(msg)

    def acknowledge() -> None:
        try:
            _atomic_write_text(
                workspace.active_run, json.dumps({**marker, "status": "committed"}, separators=(",", ":")) + "\n"
            )
        except OSError as exc:
            msg = f"memorize run committed, but could not persist its committed status at {workspace.base}: {exc}; do not resubmit"
            raise RuntimeError(msg) from exc

    result, clean = await commit_workspace(
        workspace,
        backend,
        user=marker.get("user"),
        acknowledge=acknowledge,
        cleanup_job_files=None if batch is None else batch.track_job_files(num_outputs),
        cleanup_session_indices=None if batch is None else batch.output_indices,
    )
    try:
        if batch is None and clean:
            prune_recall_mirror(workspace.mirror, set())
            workspace.active_run.unlink()
        else:
            _atomic_write_text(workspace.active_run, json.dumps(marker, separators=(",", ":")) + "\n")
    except OSError as exc:
        msg = f"memorize run committed, but cleanup failed at {workspace.base}: {exc}; do not resubmit"
        raise RuntimeError(msg) from exc
    return result
