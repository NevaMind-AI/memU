"""Where the bridging pipeline keeps its working state.

Prepare and commit must agree on every one of these paths. They used to agree by
duplicating the constants in two scripts under a ``# Must match prepare_jobs.py``
comment — a comment is not a mechanism. One object, one source of truth.

The workspace separates:
- **Shared read mirror**: hosts using the same local database share its
  ``~/.memu/mirrors/<store>/{memory,skill}`` cache.
- **Run write workspaces** (``~/.memu/runs/run-<id>/``): isolated per-run
  staging trees holding session slices, jobs, uncommitted edits, and resource logs.
- **Host-scoped persistent state** (``~/.memu/hosts/<host>/`` or ``~/.memu``
  for legacy Codex): session cursors, self-session IDs, active-run pointer, and logs.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import tempfile
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from memu.env import env, memory_mode

BASE_DIR = "~/.memu"
MIRROR_DIR_ENV = "MEMU_MIRROR_DIR"
RUNS_DIR_ENV = "MEMU_RUNS_DIR"

TRACK_DIRS: dict[str, str] = {"memory": "memory", "skill": "skill"}
"""RecallFile ``track`` -> the subdirectory its files are mirrored into."""

_RUN_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")


def database_mirror_root(root: Path) -> Path:
    """Keep prepare, retrieval, pruning and commit on the same store-specific mirror."""
    if memory_mode() != "local":
        return root
    db = env("MEMU_DB")
    if not db or db in {":memory:", "inmemory", "sqlite://", "sqlite:///:memory:"}:
        return root
    if db.startswith(("postgres://", "postgresql://")):
        from sqlalchemy.engine import make_url

        url = make_url(db).set(drivername="postgresql").difference_update_query(["password"])
        identity = url.render_as_string(hide_password=True)
    else:
        # Bare paths expand ~ in database_config. SQLAlchemy URLs do not.
        path = db.removeprefix("sqlite:///") if db.startswith("sqlite:///") else str(Path(db).expanduser())
        path, _, options = path.partition("?")
        # URI filenames can select a different store from a literal "file:" path.
        if path.startswith("file:") and options:
            identity = "sqlite-uri:" + os.path.join(os.getcwd(), path.removeprefix("file:")) + "?" + options
        else:
            identity = "sqlite:" + os.path.normcase(os.path.realpath(os.path.abspath(path)))
    key = hashlib.sha256(os.fsencode(identity)).hexdigest()[:24]
    return root / "mirrors" / key


def validate_run_id(run_id: str) -> str:
    """Validate an opaque run identifier before joining it to the runs root."""
    if not _RUN_ID_RE.fullmatch(run_id) or ".." in run_id or Path(run_id).name != run_id:
        msg = f"invalid run id: {run_id!r}"
        raise ValueError(msg)
    return run_id


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, separators=(",", ":")) + "\n")
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


@dataclass(frozen=True)
class RunWorkspace:
    """Isolated per-run staging directory under ``runs/run-<id>/``."""

    base: Path
    run_id: str

    @property
    def sessions(self) -> Path:
        """Transcripts sliced out of the host's session log this run."""
        return self.base / "sessions"

    @property
    def jobs(self) -> Path:
        """The numbered job-instruction files the agent works through."""
        return self.base / "jobs"

    @property
    def memory(self) -> Path:
        """Staging write directory for newly created or patched memory files."""
        return self.base / TRACK_DIRS["memory"]

    @property
    def skill(self) -> Path:
        """Staging write directory for newly created or patched skill files."""
        return self.base / TRACK_DIRS["skill"]

    @property
    def memory_manifest(self) -> Path:
        """Content hashes of staged files already submitted from this workspace."""
        return self.base / ".memory_manifest.json"

    @property
    def resource_log(self) -> Path:
        """Raw append-only log of files the sessions touched, written by the skill jobs."""
        return self.base / ".resource.tmp"

    @property
    def resources(self) -> Path:
        """The verified, describe-me resource file the agent annotates."""
        return self.base / "resources.md"

    @property
    def streaming_marker(self) -> Path:
        return self.base / ".streaming"

    @property
    def meta_file(self) -> Path:
        """Metadata tying this run workspace to its host and allocation timestamp."""
        return self.base / ".run.json"

    @property
    def track_dirs(self) -> list[str]:
        return list(TRACK_DIRS.values())


@dataclass(frozen=True)
class Layout:
    """The memU working tree layout for one host's bridging runs."""

    base: Path
    host: str
    mirror_base: Path | None = None
    runs_base: Path | None = None
    run_id: str | None = None

    def __post_init__(self) -> None:
        if self.run_id is not None:
            validate_run_id(self.run_id)

    @classmethod
    def default(
        cls,
        host: str,
        base: str | Path = BASE_DIR,
        *,
        mirror_base: str | Path | None = None,
        runs_base: str | Path | None = None,
        run_id: str | None = None,
    ) -> Layout:
        return cls(
            base=Path(os.path.expanduser(str(base))),
            host=host,
            mirror_base=Path(os.path.expanduser(str(mirror_base))) if mirror_base is not None else None,
            runs_base=Path(os.path.expanduser(str(runs_base))) if runs_base is not None else None,
            run_id=run_id,
        )

    @property
    def _workspace_root(self) -> Path:
        """Keep existing run workspaces discoverable when the mirror moves."""
        if self.mirror_base is not None:
            return self.mirror_base
        if override := os.environ.get(MIRROR_DIR_ENV, "").strip():
            return Path(os.path.expanduser(override))
        if self.base.name == self.host and self.base.parent.name == "hosts":
            return self.base.parent.parent
        return self.base

    @property
    def resolved_mirror_base(self) -> Path:
        """Shared read-only mirror for the configured store."""
        return database_mirror_root(self._workspace_root)

    @property
    def resolved_runs_base(self) -> Path:
        """Root directory holding ``run-<id>`` write workspaces."""
        if self.runs_base is not None:
            return self.runs_base
        if override := os.environ.get(RUNS_DIR_ENV, "").strip():
            return Path(os.path.expanduser(override))
        return self._workspace_root / "runs"

    @property
    def mirror_memory(self) -> Path:
        """Shared read-only memory mirror directory."""
        return self.resolved_mirror_base / TRACK_DIRS["memory"]

    @property
    def mirror_skill(self) -> Path:
        """Shared read-only skill mirror directory."""
        return self.resolved_mirror_base / TRACK_DIRS["skill"]

    @property
    def runs(self) -> Path:
        """Root directory containing isolated per-run write directories."""
        return self.resolved_runs_base

    @property
    def active_run_file(self) -> Path:
        """Host-scoped pointer to the active run id created by ``prepare``."""
        return self.base / f".bridging_active_run.{self.host}.json"

    def with_run(self, run_id: str | None) -> Layout:
        """Return a view of this layout bound to ``run_id`` (or unbound when ``None``)."""
        if run_id is not None:
            validate_run_id(run_id)
        return replace(self, run_id=run_id)

    def run_workspace(self, run_id: str) -> RunWorkspace:
        """Resolve one run workspace strictly below :attr:`resolved_runs_base`."""
        validate_run_id(run_id)
        runs_root = self.resolved_runs_base
        candidate = runs_root / run_id
        if candidate.is_symlink():
            msg = f"run workspace symlink is not allowed: {run_id!r}"
            raise ValueError(msg)
        resolved_root = runs_root.resolve()
        resolved_candidate = candidate.resolve()
        if resolved_candidate.parent != resolved_root:
            msg = f"run workspace escapes runs root: {run_id!r}"
            raise ValueError(msg)
        return RunWorkspace(base=candidate, run_id=run_id)

    def allocate_run(self, *, automatic: bool = False) -> RunWorkspace:
        """Atomically allocate a new ``run-<id>`` staging workspace for this host."""
        runs_root = self.resolved_runs_base
        runs_root.mkdir(parents=True, exist_ok=True)
        run_path = Path(tempfile.mkdtemp(dir=str(runs_root), prefix="run-"))
        workspace = self.run_workspace(run_path.name)
        # Publishing the metadata makes this workspace discoverable by manual commit.
        if automatic:
            workspace.streaming_marker.touch()
        _atomic_write_json(
            workspace.meta_file,
            {"run_id": workspace.run_id, "host": self.host, "created_at": time.time()},
        )
        return workspace

    def active_run_id(self) -> str | None:
        """Explicitly bound run id, or the host's currently active run if it exists."""
        if self.run_id is not None:
            return self.run_id
        if not self.active_run_file.is_file():
            return None
        try:
            payload = json.loads(self.active_run_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        rid = payload.get("run_id") if isinstance(payload, dict) else None
        if not isinstance(rid, str):
            return None
        try:
            workspace = self.run_workspace(rid)
        except ValueError:
            return None
        return rid if workspace.base.is_dir() else None

    def set_active_run(self, run_id: str) -> None:
        """Record ``run_id`` as this host's active run for unqualified CLI invocations."""
        validate_run_id(run_id)
        _atomic_write_json(self.active_run_file, {"run_id": run_id, "host": self.host})

    def clear_active_run(self, run_id: str | None = None) -> None:
        """Remove this host's active run pointer (if it still names ``run_id``)."""
        if run_id is not None:
            if not self.active_run_file.is_file():
                return
            try:
                payload = json.loads(self.active_run_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return
            if not isinstance(payload, dict) or payload.get("run_id") != run_id:
                return
        self.active_run_file.unlink(missing_ok=True)

    def pending_runs(self) -> list[RunWorkspace]:
        """Return existing run workspaces owned by this host, ordered oldest-first."""
        runs_root = self.resolved_runs_base
        if not runs_root.is_dir():
            return []
        collected: list[tuple[float, str, RunWorkspace]] = []
        for entry in runs_root.iterdir():
            if not entry.is_dir() or entry.is_symlink():
                continue
            try:
                ws = self.run_workspace(entry.name)
            except ValueError:
                continue
            try:
                meta = json.loads(ws.meta_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(meta, dict) or meta.get("host") != self.host:
                continue
            raw_created = meta.get("created_at")
            created_at = float(raw_created) if isinstance(raw_created, (int, float)) else 0.0
            collected.append((created_at, entry.name, ws))
        collected.sort(key=lambda item: (item[0], item[1]))
        return [ws for _, _, ws in collected]

    def _target_base(self) -> Path:
        rid = self.active_run_id()
        if rid is not None:
            return self.run_workspace(rid).base
        return self.base

    @property
    def sessions(self) -> Path:
        """Transcripts sliced out of the host's session log this run."""
        return self._target_base() / "sessions"

    @property
    def jobs(self) -> Path:
        """The numbered job-instruction files the agent works through."""
        return self._target_base() / "jobs"

    @property
    def memory(self) -> Path:
        """Active run's memory write directory (or ``base/memory`` if no run is active)."""
        return self._target_base() / TRACK_DIRS["memory"]

    @property
    def skill(self) -> Path:
        """Active run's skill write directory (or ``base/skill`` if no run is active)."""
        return self._target_base() / TRACK_DIRS["skill"]

    @property
    def session_manifest(self) -> Path:
        """Per-session line cursor — the *promoted* one, advanced only by a
        successful ``commit``. Scoped by host: two hosts' session keys are
        unrelated, and sharing one cursor file would let each hide the other's
        new turns."""
        return self.base / f".session_manifest.{self.host}.json"

    @property
    def session_manifest_pending(self) -> Path:
        """The cursor as ``prepare`` staged it, promoted by ``commit``.

        Two files because the two moments differ: prepare knows what it *saw*,
        only commit knows what survived into the store. Promoting on commit is
        what makes a bare ``prepare`` harmless and a run that dies mid-pipeline
        recoverable instead of silently lossy (#518)."""
        return self._target_base() / (self.session_manifest.name + ".pending")

    @property
    def run_marker(self) -> Path:
        """When this cycle's ``prepare`` began, for ``commit`` to close (ADR 0016 §10)."""
        return self.base / f".bridging_run.{self.host}.json"

    @property
    def self_sessions(self) -> Path:
        """Session ids of the bridging runs themselves, skipped by ``prepare``.

        Host-scoped like the cursor, and for the same reason: two hosts' session
        ids are unrelated, and a shared file would let one host's run id mask an
        unrelated real session on the other."""
        return self.base / f".self_sessions.{self.host}.json"

    @property
    def memory_manifest(self) -> Path:
        """Content hashes of the tracked files as of the last successful commit."""
        return self._target_base() / ".memory_manifest.json"

    @property
    def resource_log(self) -> Path:
        """Raw append-only log of files the sessions touched, written by the skill jobs."""
        return self._target_base() / ".resource.tmp"

    @property
    def resources(self) -> Path:
        """The verified, describe-me resource file the agent annotates."""
        return self._target_base() / "resources.md"

    @property
    def track_dirs(self) -> list[str]:
        return list(TRACK_DIRS.values())
