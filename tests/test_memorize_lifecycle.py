from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from memu.app.memorize import lifecycle as lifecycle_module
from memu.app.memorize.input import MemorizeInput, MessageInput
from memu.app.memorize.lifecycle import MemorizeWorkspace, PreparedMemorizeRun, commit_memorize, prepare_memorize
from memu.app.memorize.materialize import MaterializedConversation


class FakeBackend:
    def __init__(self, pages: list[list[dict[str, Any]]] | None = None) -> None:
        self.pages = pages or [[]]
        self.list_cursors: list[str | None] = []
        self.commits: list[dict[str, Any]] = []
        self.fail_list = False
        self.fail_commit = False

    async def list_all_recall_files(
        self,
        where: dict[str, Any] | None = None,
        *,
        cursor: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        del where, limit
        if self.fail_list:
            msg = "list failed"
            raise RuntimeError(msg)
        self.list_cursors.append(cursor)
        index = 0 if cursor is None else int(cursor)
        next_cursor = str(index + 1) if index + 1 < len(self.pages) else None
        return {"recall_files": self.pages[index], "next_cursor": next_cursor}

    async def progressive_retrieve(
        self,
        query: str,
        where: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        del query, where
        return {}

    async def commit_results(
        self,
        *,
        recall_files: list[dict[str, Any]] | None = None,
        resource: list[dict[str, Any]] | None = None,
        user: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        del user
        if self.fail_commit:
            msg = "commit failed"
            raise RuntimeError(msg)
        payload = {"recall_files": recall_files or [], "resource": resource or []}
        self.commits.append(payload)
        return {"recall_files": payload["recall_files"], "resources": payload["resource"]}


def _input(content: str = "Hello") -> MemorizeInput:
    return MemorizeInput(items=[MessageInput(role="user", content=content)])


@pytest.fixture(autouse=True)
def embedded_templates(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lifecycle_module.templates, "resolve", lambda _name, embedded: embedded)


@pytest.mark.parametrize("fail", [False, True])
async def test_commit_empty_memory_cleanup(tmp_path: Path, fail: bool) -> None:
    backend = FakeBackend()
    workspace = MemorizeWorkspace(tmp_path / "workspace")
    await prepare_memorize(_input(), workspace, backend, verify_command="memu verify")
    workspace.memory.mkdir(exist_ok=True)
    path = workspace.memory / "empty.md"
    path.write_text("---\nname: empty\nempty: true\n---\n \t\n", encoding="utf-8")
    backend.fail_commit = fail
    if fail:
        with pytest.raises(RuntimeError, match="commit failed"):
            await commit_memorize(workspace, backend)
        assert path.exists()
        assert workspace.active_run.exists()
    else:
        await commit_memorize(workspace, backend)
        assert not path.exists()
        assert "memory/empty.md" not in workspace.manifest.read_text(encoding="utf-8")


async def test_prepare_mirrors_all_pages_and_returns_ordered_jobs(tmp_path: Path) -> None:
    backend = FakeBackend([
        [{"name": "profile", "track": "memory", "description": "user profile", "content": "likes tea"}],
        [
            {"name": "deploy", "track": "skill", "description": "deploy workflow", "content": "ship it"},
            {"name": "ignored", "track": "other", "description": "ignored", "content": "ignored"},
        ],
    ])
    workspace = MemorizeWorkspace(tmp_path / "workspace")

    prepared = await prepare_memorize(
        memorize_input=_input(), workspace=workspace, backend=backend, verify_command="memu verify"
    )

    assert backend.list_cursors == [None, "1"]
    assert [path.name for path in prepared.jobs] == ["1.txt", "2.txt", "3.txt"]
    assert not list(workspace.memory.iterdir())
    assert not list(workspace.skill.iterdir())
    for job, target, filename in [
        (prepared.jobs[0], workspace.memory, "profile.md"),
        (prepared.jobs[1], workspace.skill, "deploy.md"),
    ]:
        mirror = workspace.mirror / target.name
        instructions = job.read_text(encoding="utf-8")
        assert f"Never modify `{target}`" not in instructions
        assert f"Never modify `{mirror}`" in instructions
        assert f"under `{target}`" in instructions
        assert (mirror / filename).is_file()
    assert not (workspace.base / "other" / "ignored.md").exists()
    assert str(prepared.transcript.memory_path) in prepared.jobs[0].read_text(encoding="utf-8")
    assert str(prepared.transcript.skill_path) in prepared.jobs[1].read_text(encoding="utf-8")
    assert "memu verify" in prepared.jobs[-1].read_text(encoding="utf-8")
    assert workspace.active_run.read_text(encoding="utf-8") == '{"schema_version":"1.0"}\n'

    await commit_memorize(workspace, backend)
    assert backend.commits[0]["recall_files"] == []


def test_prepared_run_accepts_single_transcript_constructor(tmp_path: Path) -> None:
    transcript = MaterializedConversation(tmp_path / "1.jsonl", tmp_path / "1_full.jsonl")
    jobs = [tmp_path / "1.txt"]

    prepared = PreparedMemorizeRun(transcript=transcript, jobs=jobs)

    assert prepared.transcript is transcript
    assert prepared.transcripts == [transcript]
    assert prepared.jobs == jobs
    assert PreparedMemorizeRun(transcript, jobs) == prepared
    with pytest.raises(ValueError, match="at least one transcript"):
        PreparedMemorizeRun(transcript=[], jobs=[])


async def test_prepare_batch_materializes_sessions_and_orders_jobs(tmp_path: Path) -> None:
    workspace = MemorizeWorkspace(tmp_path / "workspace")

    prepared = await prepare_memorize(
        [_input("First"), _input("Second")], workspace, FakeBackend(), verify_command="memu verify"
    )

    assert [path.name for path in prepared.jobs] == ["1.txt", "2.txt", "3.txt", "4.txt", "5.txt"]
    assert (workspace.input / "1.jsonl").is_file()
    assert (workspace.input / "2.jsonl").is_file()
    assert (workspace.input / "1_full.jsonl").is_file()
    assert (workspace.input / "2_full.jsonl").is_file()
    assert str(workspace.input / "1.jsonl") in prepared.jobs[0].read_text(encoding="utf-8")
    assert str(workspace.input / "2.jsonl") in prepared.jobs[1].read_text(encoding="utf-8")
    assert str(workspace.input / "1_full.jsonl") in prepared.jobs[2].read_text(encoding="utf-8")
    assert str(workspace.input / "2_full.jsonl") in prepared.jobs[3].read_text(encoding="utf-8")
    assert "memu verify" in prepared.jobs[4].read_text(encoding="utf-8")
    for job, target in zip(prepared.jobs[:4], [workspace.memory] * 2 + [workspace.skill] * 2, strict=True):
        mirror = workspace.mirror / target.name
        assert mirror.is_dir() and target.is_dir()
        instructions = job.read_text(encoding="utf-8")
        assert f"Never modify `{mirror}`" in instructions
        assert f"under `{target}`" in instructions


async def test_commit_submits_only_changed_recall_files_and_resources(tmp_path: Path) -> None:
    backend = FakeBackend([
        [{"name": "profile", "track": "memory", "description": "user profile", "content": "likes tea"}],
    ])
    workspace = MemorizeWorkspace(tmp_path / "workspace")
    await prepare_memorize(_input(), workspace, backend, verify_command="memu verify")
    (workspace.memory / "profile.md").write_text(
        "---\nname: profile\ndescription: user profile\n---\nlikes dark roast",
        encoding="utf-8",
    )
    assert "likes tea" in (workspace.mirror / "memory" / "profile.md").read_text(encoding="utf-8")
    (workspace.skill / "brew.md").write_text(
        "---\nname: brew\ndescription: brew coffee\n---\ngrind then pour",
        encoding="utf-8",
    )
    workspace.resources.write_text(
        "---\npath: /workspace/coffee.md\ndescription: coffee notes\n---\n",
        encoding="utf-8",
    )

    result = await commit_memorize(workspace, backend)

    committed = backend.commits[0]
    assert [(item["track"], item["name"]) for item in committed["recall_files"]] == [
        ("memory", "profile"),
        ("skill", "brew"),
    ]
    assert committed["resource"] == [{"path": "/workspace/coffee.md", "description": "coffee notes"}]
    assert len(result["recall_files"]) == 2
    assert not workspace.active_run.exists()
    assert list(workspace.jobs.glob("*.txt")) == []
    assert list(workspace.input.glob("*.jsonl")) == []
    assert not (workspace.mirror / "memory" / "profile.md").exists()
    assert not workspace.resources.exists()


async def test_prepare_rejects_second_session_without_touching_active_run(tmp_path: Path) -> None:
    backend = FakeBackend()
    workspace = MemorizeWorkspace(tmp_path / "workspace")
    prepared = await prepare_memorize(_input(), workspace, backend, verify_command="memu verify")
    marker = workspace.active_run.read_bytes()
    transcript = prepared.transcript.memory_path.read_bytes()

    with pytest.raises(RuntimeError, match="already has an active run"):
        await prepare_memorize(_input("Second"), workspace, backend, verify_command="memu verify")

    assert workspace.active_run.read_bytes() == marker
    assert prepared.transcript.memory_path.read_bytes() == transcript
    assert backend.list_cursors == [None]


async def test_prepare_failure_does_not_open_a_run(tmp_path: Path) -> None:
    backend = FakeBackend()
    backend.fail_list = True
    workspace = MemorizeWorkspace(tmp_path / "workspace")

    with pytest.raises(RuntimeError, match="list failed"):
        await prepare_memorize(_input(), workspace, backend, verify_command="memu verify")

    assert not workspace.active_run.exists()


async def test_failed_commit_preserves_run_for_retry(tmp_path: Path) -> None:
    backend = FakeBackend()
    workspace = MemorizeWorkspace(tmp_path / "workspace")
    await prepare_memorize(_input(), workspace, backend, verify_command="memu verify")
    workspace.memory.mkdir(parents=True, exist_ok=True)
    (workspace.memory / "note.md").write_text("---\nname: note\n---\nremember me", encoding="utf-8")
    backend.fail_commit = True

    with pytest.raises(RuntimeError, match="commit failed"):
        await commit_memorize(workspace, backend)

    assert workspace.active_run.exists()
    assert list(workspace.jobs.glob("*.txt"))
    assert list(workspace.input.glob("*.jsonl"))
    assert (workspace.memory / "note.md").exists()

    backend.fail_commit = False
    await commit_memorize(workspace, backend)
    assert [item["name"] for item in backend.commits[0]["recall_files"]] == ["note"]
    assert not workspace.active_run.exists()


async def test_committed_marker_write_failure_reports_acknowledgement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = FakeBackend()
    workspace = MemorizeWorkspace(tmp_path / "workspace")
    await prepare_memorize(_input(), workspace, backend, verify_command="memu verify")
    before = workspace.active_run.read_bytes()

    def fail_write(*_args: Any) -> None:
        msg = "marker cannot be replaced"
        raise PermissionError(msg)

    monkeypatch.setattr(lifecycle_module, "_atomic_write_text", fail_write)
    with pytest.raises(RuntimeError, match=r"committed, but could not persist.*do not resubmit"):
        await commit_memorize(workspace, backend)
    assert len(backend.commits) == 1
    assert workspace.active_run.read_bytes() == before
    assert list(workspace.jobs.glob("*.txt"))


async def test_noop_commit_allows_next_session(tmp_path: Path) -> None:
    backend = FakeBackend()
    workspace = MemorizeWorkspace(tmp_path / "workspace")
    await prepare_memorize(_input(), workspace, backend, verify_command="memu verify")

    result = await commit_memorize(workspace, backend)
    next_run = await prepare_memorize(_input("Second"), workspace, backend, verify_command="memu verify")

    assert result == {"recall_files": [], "resources": []}
    assert backend.commits[0] == {"recall_files": [], "resource": []}
    assert next_run.transcript.memory_path.is_file()


async def test_commit_requires_active_run(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="no active run"):
        await commit_memorize(MemorizeWorkspace(tmp_path / "workspace"), FakeBackend())


async def test_commit_of_preexisting_in_place_run_uses_its_baseline(tmp_path: Path) -> None:
    workspace = MemorizeWorkspace(tmp_path)
    workspace.memory.mkdir()
    note = workspace.memory / "note.md"
    note.write_text("---\nname: note\n---\noriginal", encoding="utf-8")
    lifecycle_module.prepare_jobs(
        workspace, workspace.base, 0, verify_command="verify", resolve_template=lambda _name, fallback: fallback
    )
    workspace.active_run.write_text('{"schema_version":"1.0"}', encoding="utf-8")
    note.write_text("---\nname: note\n---\nlegacy edit", encoding="utf-8")
    backend = FakeBackend()
    await commit_memorize(workspace, backend)
    assert [note["content"] for note in backend.commits[0]["recall_files"]] == ["legacy edit"]
