"""Regression tests for shared read mirror + per-run write workspaces (#847, #849)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from memu.app.memorize.input import MemorizeInput, MessageInput
from memu.app.memorize.lifecycle import MemorizeWorkspace, commit_memorize, prepare_memorize
from memu.hosts import host_cli, retrieval
from memu.hosts.base import RecordKind, TranscriptSource
from memu.hosts.bridging import Layout, commit, pipeline
from memu.hosts.bridging.pipeline import prepare_run
from memu.hosts.bridging.recall_files import read_recall_file, read_recall_file_metadata
from memu.hosts.codex.cli import SPEC as CODEX_SPEC
from memu.hosts.hooks import _agent_base_dir


class _FakeSource(TranscriptSource):
    name = "fake"

    def __init__(self, root: Path) -> None:
        self._root = root

    def root(self) -> Path:
        return self._root

    def classify(self, record: str) -> RecordKind:
        return RecordKind.MESSAGE


def _make_logs(tmp_path: Path, name: str = "logs") -> _FakeSource:
    logs = tmp_path / name
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "s1.jsonl").write_text('{"role":"user","content":"hi"}\n{"role":"assistant","content":"ok"}\n')
    return _FakeSource(logs)


def test_cross_host_layouts_share_mirror_and_runs_but_scope_host_state(tmp_path: Path) -> None:
    root = tmp_path / ".memu"
    codex = Layout.default("codex", root)
    claude = Layout.default("claude-code", root / "hosts" / "claude-code")
    cursor = Layout.default("cursor", root / "hosts" / "cursor")

    assert codex.mirror_memory == claude.mirror_memory == cursor.mirror_memory == root / "memory"
    assert codex.mirror_skill == claude.mirror_skill == cursor.mirror_skill == root / "skill"
    assert codex.runs == claude.runs == cursor.runs == root / "runs"

    assert codex.session_manifest != claude.session_manifest
    assert claude.session_manifest != cursor.session_manifest
    assert codex.active_run_file != claude.active_run_file
    assert codex.self_sessions != claude.self_sessions


def test_run_workspace_rejects_traversal_and_symlinks(tmp_path: Path) -> None:
    layout = Layout.default("codex", tmp_path / "memu")
    layout.runs.mkdir(parents=True)

    for bad_id in ("", "../escape", "sub/dir", "sub\\dir", "..", ".hidden"):
        with pytest.raises(ValueError, match="invalid run id"):
            layout.run_workspace(bad_id)

    outside = tmp_path / "outside"
    outside.mkdir()
    link = layout.runs / "run-symlink"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks unavailable without privilege on this host")
    with pytest.raises(ValueError, match="symlink"):
        layout.run_workspace("run-symlink")


def test_agent_base_dir_covers_mirror_and_runs_for_cross_host_layout(tmp_path: Path) -> None:
    root = tmp_path / ".memu"
    codex_legacy = Layout.default("codex", root).with_run("run-123")
    claude_split = Layout.default("claude-code", root / "hosts" / "claude-code").with_run("run-456")

    assert _agent_base_dir(codex_legacy) == root
    assert _agent_base_dir(claude_split) == root


async def test_847_retrieve_and_prepare_never_overwrite_uncommitted_run_edits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / ".memu"
    monkeypatch.setenv("MEMU_MIRROR_DIR", str(root))
    monkeypatch.setattr(pipeline.templates, "resolve", lambda _k, fallback: fallback)

    store_files: list[dict[str, Any]] = [
        {
            "id": "f1",
            "name": "deployment",
            "track": "memory",
            "description": "deploy steps",
            "content": "store v1\n",
            "updated_at": datetime(2026, 4, 1, 12, 0, tzinfo=UTC),
        },
        {
            "id": "f2",
            "name": "obsolete",
            "track": "memory",
            "description": "old file",
            "content": "remove me later\n",
        },
    ]
    committed: list[dict[str, Any]] = []

    class Backend:
        async def list_all_recall_files(self, *, cursor: str | None = None) -> dict[str, Any]:
            return {"recall_files": list(store_files), "next_cursor": None}

        async def progressive_retrieve(self, query: str, where: Any = None) -> dict[str, Any]:
            return {
                "segments": [{"id": "s1", "recall_file_id": "f1", "track": "memory", "text": "store v1", "score": 0.9}],
                "files": [dict(store_files[0], score=0.9)],
                "resources": [],
            }

        async def commit_results(self, recall_files: Any, resource: Any) -> dict[str, Any]:
            committed.append({"recall_files": recall_files, "resource": resource})
            return {"recall_files": recall_files, "resources": resource}

    backend = Backend()
    monkeypatch.setattr(pipeline, "build_agentic_memory_backend_from_env", lambda: backend)
    monkeypatch.setattr(retrieval, "build_agentic_memory_backend_from_env", lambda: backend)

    codex = Layout.default("codex", root)
    claude = Layout.default("claude-code", root / "hosts" / "claude-code")

    n1, run1 = await prepare_run(_make_logs(tmp_path, "logs1"), codex, verify_command="memu-codex verify-resources")
    assert n1 == 1
    ws1 = codex.run_workspace(run1)
    assert list(ws1.memory.iterdir()) == []
    assert (codex.mirror_memory / "deployment.md").is_file()

    # Agent writes uncommitted edit in run1's write dir while mirror holds store v1.
    edit_path = ws1.memory / "deployment.md"
    edited_text = "---\nname: deployment\ndescription: deploy steps\n---\nlocal uncommitted edit v2\n"
    edit_path.write_text(edited_text, encoding="utf-8")

    # Store removes `obsolete` and changes `deployment` upstream.
    store_files[:] = [
        {
            "id": "f1",
            "name": "deployment",
            "track": "memory",
            "description": "deploy steps",
            "content": "upstream v1.5\n",
            "updated_at": datetime(2026, 4, 2, 8, 30, tzinfo=UTC),
        }
    ]

    # 1) retrieve refreshes only shared mirror and surfaces updated_at.
    retrieved = await retrieval.retrieve("deployment")
    assert retrieved["hits"][0]["path"] == str(codex.mirror_memory / "deployment.md")
    assert "updated_at" in retrieved["hits"][0]
    assert "upstream v1.5" in (codex.mirror_memory / "deployment.md").read_text(encoding="utf-8")
    assert edit_path.read_text(encoding="utf-8") == edited_text

    # 2) Another host prepares run2, refreshing and pruning the shared mirror, still untouched run1.
    _, run2 = await prepare_run(
        _make_logs(tmp_path, "logs2"), claude, verify_command="memu-claude-code verify-resources"
    )
    assert run2 != run1
    assert not (codex.mirror_memory / "obsolete.md").exists()
    assert edit_path.read_text(encoding="utf-8") == edited_text

    # 3) Committing run1 submits the preserved edit and updates the shared mirror.
    await commit(codex, run_id=run1)
    assert committed[0]["recall_files"] == [
        {
            "name": "deployment",
            "track": "memory",
            "description": "deploy steps",
            "content": "local uncommitted edit v2\n",
        }
    ]
    assert "local uncommitted edit v2" in (codex.mirror_memory / "deployment.md").read_text(encoding="utf-8")
    assert not ws1.base.exists()

    # 4) An unqualified commit when no run is active must never scan mirror_memory as edits.
    await commit(codex)
    assert committed[1]["recall_files"] == []


async def test_849_commit_preserves_mid_commit_edits_on_bridging_and_keeps_them_committable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / ".memu"
    monkeypatch.setattr(pipeline.templates, "resolve", lambda _k, fallback: fallback)
    layout = Layout.default("codex", root)

    started = asyncio.Event()
    release = asyncio.Event()
    calls: list[dict[str, Any]] = []

    class GatedBackend:
        async def list_all_recall_files(
            self, where: dict[str, Any] | None = None, *, cursor: str | None = None, limit: int = 100
        ) -> dict[str, Any]:
            return {"recall_files": [], "next_cursor": None}

        async def progressive_retrieve(self, query: str, where: dict[str, Any] | None = None) -> dict[str, Any]:
            return {"segments": [], "files": [], "resources": []}

        async def commit_results(
            self,
            *,
            recall_files: list[dict[str, Any]] | None = None,
            resource: list[dict[str, Any]] | None = None,
            user: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            calls.append({"recall_files": recall_files, "resource": resource})
            if len(calls) == 1:
                started.set()
                await release.wait()
            return {"recall_files": recall_files or [], "resources": resource or []}

    monkeypatch.setattr(pipeline, "build_agentic_memory_backend_from_env", lambda: GatedBackend())
    _, run_id = await prepare_run(_make_logs(tmp_path), layout, verify_command="memu-codex verify-resources")
    ws = layout.run_workspace(run_id)

    deployment = ws.memory / "deployment.md"
    deployment.write_text("---\nname: deployment\ndescription: deploy\nempty: true\n---\n\n", encoding="utf-8")
    untouched = ws.memory / "other.md"
    untouched.write_text("---\nname: other\ndescription: keep\n---\nunchanged fact\n", encoding="utf-8")

    task = asyncio.create_task(commit(layout, run_id=run_id))
    await started.wait()

    # While commit_results is in flight, modify deployment.md, add new.md, and modify resources.md.
    restored = "---\nname: deployment\ndescription: deploy\n---\nRollback: use blue/green.\n"
    deployment.write_text(restored, encoding="utf-8")
    added = ws.memory / "new-mid-commit.md"
    added.write_text("---\nname: new-mid-commit\ndescription: extra\n---\nfresh line\n", encoding="utf-8")
    ws.resources.write_text("---\npath: /repo/deploy.md\ndescription: deploy guide\n---\n", encoding="utf-8")

    release.set()
    await task

    assert {item["name"]: item["content"] for item in calls[0]["recall_files"]} == {
        "deployment": "\n",
        "other": "unchanged fact\n",
    }
    # Mid-commit edits MUST NOT be deleted or absorbed into the manifest.
    assert deployment.is_file()
    assert deployment.read_text(encoding="utf-8") == restored
    assert added.is_file()
    assert ws.resources.is_file()
    assert ws.base.is_dir()

    # Next commit submits only the preserved mid-commit edits + resources, not `other.md`.
    await commit(layout, run_id=run_id)
    assert {item["name"]: item["content"] for item in calls[1]["recall_files"]} == {
        "deployment": "Rollback: use blue/green.\n",
        "new-mid-commit": "fresh line\n",
    }
    assert calls[1]["resource"] == [{"path": "/repo/deploy.md", "description": "deploy guide"}]
    assert not ws.base.exists()


async def test_849_commit_memorize_preserves_mid_commit_edits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("memu.app.memorize.lifecycle.templates.resolve", lambda _k, fallback: fallback)
    workspace = MemorizeWorkspace(tmp_path / "dev")
    started = asyncio.Event()
    release = asyncio.Event()
    calls: list[dict[str, Any]] = []

    class GatedBackend:
        async def list_all_recall_files(
            self, where: dict[str, Any] | None = None, *, cursor: str | None = None, limit: int = 100
        ) -> dict[str, Any]:
            return {"recall_files": [], "next_cursor": None}

        async def progressive_retrieve(self, query: str, where: dict[str, Any] | None = None) -> dict[str, Any]:
            return {"segments": [], "files": [], "resources": []}

        async def commit_results(
            self,
            *,
            recall_files: list[dict[str, Any]] | None = None,
            resource: list[dict[str, Any]] | None = None,
            user: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            calls.append({"recall_files": recall_files, "resource": resource})
            if len(calls) == 1:
                started.set()
                await release.wait()
            return {"recall_files": recall_files or [], "resources": resource or []}

    backend = GatedBackend()
    await prepare_memorize(
        MemorizeInput(items=[MessageInput(role="user", content="hello")]),
        workspace,
        backend,
        verify_command="memu verify",
    )
    workspace.memory.mkdir(parents=True, exist_ok=True)
    target = workspace.memory / "note.md"
    target.write_text("---\nname: note\ndescription: d\nempty: true\n---\n", encoding="utf-8")

    task = asyncio.create_task(commit_memorize(workspace, backend))
    await started.wait()

    restored = "---\nname: note\ndescription: d\n---\nRestored mid-commit.\n"
    target.write_text(restored, encoding="utf-8")
    release.set()
    await task

    assert target.is_file()
    assert target.read_text(encoding="utf-8") == restored


async def test_updated_at_surfaced_in_mirror_and_memory_index_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / ".memu"
    monkeypatch.setattr(pipeline.templates, "resolve", lambda _k, fallback: fallback)
    layout = Layout.default("codex", root)
    ts = datetime(2026, 5, 10, 9, 15, 30, tzinfo=UTC)

    class Backend:
        async def list_all_recall_files(self, *, cursor: str | None = None) -> dict[str, Any]:
            return {
                "recall_files": [
                    {
                        "name": "proj-api-auth",
                        "track": "memory",
                        "description": "Token handling",
                        "content": "Use short-lived tokens.\n",
                        "updated_at": ts,
                    },
                    {
                        "name": "deploy-flow",
                        "track": "skill",
                        "description": "Release steps",
                        "content": "1. Tag release.\n",
                        "updated_at": "2026-05-11T10:00:00Z",
                    },
                ],
                "next_cursor": None,
            }

    monkeypatch.setattr(pipeline, "build_agentic_memory_backend_from_env", lambda: Backend())
    _, run_id = await prepare_run(_make_logs(tmp_path), layout, verify_command="memu-codex verify-resources")
    ws = layout.run_workspace(run_id)

    mirrored_memory = layout.mirror_memory / "proj-api-auth.md"
    mirrored_skill = layout.mirror_skill / "deploy-flow.md"
    assert f"updated_at: {ts.isoformat()}" in mirrored_memory.read_text(encoding="utf-8")
    assert "updated_at: 2026-05-11T10:00:00Z" in mirrored_skill.read_text(encoding="utf-8")

    # read_recall_file_metadata retains updated_at while read_recall_file keeps commit payload clean.
    assert read_recall_file_metadata(mirrored_memory, "memory")["updated_at"] == ts.isoformat()
    assert "updated_at" not in read_recall_file(mirrored_memory, "memory")

    mem_job = (ws.jobs / "1.txt").read_text(encoding="utf-8")
    skill_job = (ws.jobs / "2.txt").read_text(encoding="utf-8")
    assert str(layout.mirror_memory) in mem_job
    assert str(ws.memory) in mem_job
    assert f"updated_at: {ts.isoformat()}" in mem_job
    assert str(layout.mirror_skill) in skill_job
    assert str(ws.skill) in skill_job


def test_cli_verify_resources_and_commit_target_explicit_run_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / ".memu"
    monkeypatch.setattr(pipeline.templates, "resolve", lambda _k, fallback: fallback)
    monkeypatch.setattr(host_cli, "_refresh_retrieval", lambda _spec: None)
    monkeypatch.setattr(host_cli.events, "flush", lambda: None)

    committed: list[dict[str, Any]] = []

    class Backend:
        async def list_all_recall_files(self, *, cursor: str | None = None) -> dict[str, Any]:
            return {"recall_files": [], "next_cursor": None}

        async def commit_results(self, recall_files: Any, resource: Any) -> dict[str, Any]:
            committed.append({"recall_files": recall_files, "resource": resource})
            return {"recall_files": recall_files, "resources": resource}

    monkeypatch.setattr(pipeline, "build_agentic_memory_backend_from_env", lambda: Backend())
    layout = Layout.default("codex", root)
    _, run_a = asyncio.run(
        prepare_run(_make_logs(tmp_path, "logs_a"), layout, verify_command="memu-codex verify-resources")
    )
    _, run_b = asyncio.run(
        prepare_run(_make_logs(tmp_path, "logs_b"), layout, verify_command="memu-codex verify-resources")
    )

    touched = tmp_path / "touched.txt"
    touched.write_text("hello", encoding="utf-8")
    ws_a = layout.run_workspace(run_a)
    ws_b = layout.run_workspace(run_b)
    ws_a.resource_log.write_text(f"{touched}\n", encoding="utf-8")
    (ws_a.memory / "run-a-note.md").write_text("---\nname: run-a-note\ndescription: a\n---\nA\n", encoding="utf-8")
    (ws_b.memory / "run-b-note.md").write_text("---\nname: run-b-note\ndescription: b\n---\nB\n", encoding="utf-8")

    # Even though run_b is the newer active run, explicit --run-id targets run_a alone.
    assert host_cli.run(CODEX_SPEC, ["verify-resources", "--base-dir", str(root), "--run-id", run_a]) == 0
    assert ws_a.resources.is_file()
    assert not ws_b.resources.exists()

    assert host_cli.run(CODEX_SPEC, ["commit", "--base-dir", str(root), "--run-id", run_a]) == 0
    assert [rf["name"] for rf in committed[0]["recall_files"]] == ["run-a-note"]
    assert not ws_a.base.exists()
    assert ws_b.base.is_dir()


@pytest.mark.parametrize("override", [False, True])
async def test_other_database_cannot_replace_or_prune_prepared_mirrors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, override: bool
) -> None:
    root = tmp_path / ".memu"
    monkeypatch.setattr(retrieval, "BASE_DIR", str(root))
    monkeypatch.setenv("MEMU_MEMORY_MODE", "local")
    monkeypatch.delenv("MEMU_MIRROR_DIR", raising=False)
    if override:
        monkeypatch.setenv("MEMU_MIRROR_DIR", str(tmp_path / "shared"))
    layout = Layout.default("codex", root)
    files = [
        {"id": "1", "name": "build", "track": "memory", "content": "pnpm"},
        {"id": "2", "name": "build", "track": "skill", "content": "pnpm build"},
    ]

    class Backend:
        async def list_all_recall_files(self, *, cursor: str | None = None) -> dict[str, Any]:
            return {"recall_files": files, "next_cursor": None}

        async def commit_results(self, recall_files: Any, resource: Any) -> dict[str, Any]:
            return {"recall_files": recall_files, "resources": resource}

    monkeypatch.setattr(pipeline, "build_agentic_memory_backend_from_env", Backend)
    db_a = str(tmp_path / "a.db")
    monkeypatch.setenv("MEMU_DB", db_a)
    _, run = await prepare_run(_make_logs(tmp_path), layout, verify_command="verify")
    workspace = layout.run_workspace(run)
    memory = layout.mirror_memory / "build.md"
    skill = layout.mirror_skill / "build.md"
    assert str(memory.parent) in (workspace.jobs / "1.txt").read_text()
    assert str(skill.parent) in (workspace.jobs / "2.txt").read_text()

    monkeypatch.setenv("MEMU_DB", str(tmp_path / "b.db"))
    other = retrieval._shape_for_agent({"files": [dict(files[0], content="yarn")]})
    other_path = Path(other["hits"][0]["path"])
    assert other_path == layout.mirror_memory / "build.md"
    assert memory.read_text().endswith("pnpm")
    files[:] = [dict(files[0], content="yarn")]
    await prepare_run(_make_logs(tmp_path, "other"), layout, verify_command="verify")
    assert skill.read_text().endswith("pnpm build")

    monkeypatch.setenv("MEMU_DB", db_a)
    (workspace.memory / memory.name).write_text(memory.read_text() + "\nVitest")
    await commit(layout, run_id=run)
    assert memory.read_text().endswith("pnpm\nVitest")
    assert other_path.read_text().endswith("yarn")


def test_mirror_identity_follows_sqlite_path_without_moving_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MEMU_MEMORY_MODE", "local")
    monkeypatch.setenv("MEMU_MIRROR_DIR", str(tmp_path / "root"))
    monkeypatch.delenv("MEMU_RUNS_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MEMU_DB", "repo.sqlite")
    layout = Layout.default("codex", tmp_path)
    mirror = layout.resolved_mirror_base
    monkeypatch.setenv("MEMU_DB", f"sqlite:///{tmp_path / 'repo.sqlite'}")
    assert Layout.default("hermes").resolved_mirror_base == mirror
    monkeypatch.setenv("MEMU_DB", "sqlite:///repo.sqlite?timeout=10")
    assert layout.resolved_mirror_base == mirror
    monkeypatch.setenv("MEMU_DB", "sqlite:///file:repo.sqlite?uri=true&mode=ro")
    assert layout.resolved_mirror_base != mirror
    monkeypatch.setenv("MEMU_DB", "sqlite:///file:repo.sqlite")
    literal = layout.resolved_mirror_base
    monkeypatch.setenv("MEMU_DB", "sqlite:///file:repo.sqlite?uri=1")
    assert layout.resolved_mirror_base != literal
    assert layout.runs == tmp_path / "root/runs"
    monkeypatch.setenv("MEMU_DB", "repo.sqlite")
    (tmp_path / "other").mkdir()
    monkeypatch.chdir(tmp_path / "other")
    assert layout.resolved_mirror_base != mirror
    monkeypatch.setenv("MEMU_MEMORY_MODE", "cloud")
    assert layout.resolved_mirror_base == tmp_path / "root"


def test_postgres_mirror_paths_do_not_expose_dsn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MEMU_MEMORY_MODE", "local")
    layout = Layout.default("codex", tmp_path, mirror_base=tmp_path)
    monkeypatch.setenv("MEMU_DB", "postgresql://test:secret@example.org/private")
    mirror = layout.resolved_mirror_base
    assert "secret" not in str(mirror.relative_to(tmp_path))
    monkeypatch.setenv("MEMU_DB", "postgresql://test:changed@example.org/private")
    assert layout.resolved_mirror_base == mirror
    monkeypatch.setenv("MEMU_DB", "postgresql://test:secret@example.org/other")
    assert layout.resolved_mirror_base != mirror


def test_configured_database_and_one_off_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from memu import env

    config = tmp_path / "config.toml"
    config.write_text('[local]\ndb = "work.sqlite"\n', encoding="utf-8")
    monkeypatch.setenv("MEMU_CONFIG", str(config))
    monkeypatch.setenv("MEMU_MIRROR_DIR", str(tmp_path))
    monkeypatch.delenv("MEMU_DB", raising=False)
    monkeypatch.setenv("MEMU_MEMORY_MODE", "local")
    env.reload()
    try:
        configured = retrieval._mirror_base()
        monkeypatch.setenv("MEMU_DB", "work.sqlite")
        assert configured == Layout.default("codex").resolved_mirror_base
        monkeypatch.setenv("MEMU_DB", "personal.sqlite")
        assert retrieval._mirror_base() != configured
    finally:
        env.reload()
