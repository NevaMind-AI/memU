from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from memu import cli
from memu.app.memorize import (
    MemorizeInput,
    MemorizeWorkspace,
    MessageInput,
    ToolResultInput,
    commit_memorize_batch,
    plan_memorize_batches,
    prepare_memorize,
)
from memu.hosts import host_cli
from memu.hosts.codex.cli import SPEC
from tests.test_agentic import FakeEmbeddingClient, make_service


@pytest.mark.parametrize("seeded", [False, True])
def test_developer_and_codex_stage_and_commit_the_same_two_track_outputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], seeded: bool
) -> None:
    developer = tmp_path / "developer"
    host = tmp_path / "host"
    store, other_store = tmp_path / "shared.db", tmp_path / "other.db"
    monkeypatch.setenv("MEMU_MEMORY_MODE", "local")
    monkeypatch.setenv("MEMU_DB", str(store))
    monkeypatch.setenv("MEMU_MIRROR_DIR", str(host))
    monkeypatch.setenv("MEMU_RUNS_DIR", str(host / "runs"))
    monkeypatch.setattr(cli, "MEMORIZE_WORKSPACE", str(developer))
    monkeypatch.setattr("memu.app.service.build_embedding_client", lambda _cfg: FakeEmbeddingClient())

    def seed(db: Path, content: str) -> None:
        payload = tmp_path / "seed.json"
        payload.write_text(json.dumps({"recall_files": [{"name": "notes", "content": content}]}), encoding="utf-8")
        assert cli.main(["commit", str(payload), "--db", str(db)]) == 0
        capsys.readouterr()

    if seeded:
        seed(store, "original shared notes")
    seed(other_store, "other store only")
    logs = tmp_path / "logs"
    logs.mkdir()
    payload_paths = []
    for index in (1, 2):
        content = f"Session {index}: " + "coffee " * 2500  # Too large for Host short-session coalescing.
        payload = tmp_path / f"payload-{index}.json"
        payload.write_text(
            json.dumps({"items": [{"type": "message", "role": "user", "content": content}]}), encoding="utf-8"
        )
        payload_paths.append(str(payload))
        log = logs / f"rollout-2026-01-0{index}T00-00-00-session.jsonl"
        record = {
            "type": "response_item",
            "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": content}]},
        }
        log.write_text(json.dumps(record) + "\n", encoding="utf-8")
        os.utime(log, (index, index))

    def developer_prepare(db: Path) -> dict:
        assert cli.main(["memorize", "prepare", *payload_paths, "--db", str(db), "--json"]) == 0
        result = json.loads(capsys.readouterr().out)
        assert isinstance(result, dict)
        return result

    prepared = developer_prepare(store)
    isolated = developer_prepare(other_store)
    dev_run = Path(prepared["workspace"])
    isolated_note = Path(isolated["workspace"]) / "mirror/memory/notes.md"
    assert "other store only" in isolated_note.read_text(encoding="utf-8")

    host_args = ["--base-dir", str(host)]
    assert host_cli.run(SPEC, ["prepare", *host_args, "--session-dir", str(logs)]) == 0
    capsys.readouterr()
    host_run = next((host / "runs").glob("run-*"))
    assert len(prepared["jobs"]) == len(list((host_run / "jobs").glob("*.txt"))) == 5

    resource = tmp_path / "reference.md"
    resource.write_text("reference", encoding="utf-8")
    for run, mirror in [(dev_run, dev_run / "mirror"), (host_run, host)]:
        assert not list((run / "memory").iterdir())
        assert not list((run / "skill").iterdir())
        note = mirror / "memory/notes.md"
        assert note.is_file() is seeded
        if seeded:
            assert "original shared notes" in note.read_text(encoding="utf-8")
        for job_index in (1, 2, 3, 4):
            track = "memory" if job_index < 3 else "skill"
            job = (run / "jobs" / f"{job_index}.txt").read_text(encoding="utf-8")
            assert f"Never modify `{mirror / track}`" in job
            assert str(run / track) in job
        staged = run / "memory/notes.md"
        staged.write_text("---\nname: notes\n---\nfirst", encoding="utf-8")
        staged.write_text(staged.read_text(encoding="utf-8").replace("first", "same-name update"), encoding="utf-8")
        (run / "skill/check.md").write_text("---\nname: check\n---\ncheck coffee", encoding="utf-8")
        (run / ".resource.tmp").write_text(f"{resource}\n", encoding="utf-8")

    assert cli.main(["memorize", "verify-resources", prepared["run_id"]]) == 0
    assert host_cli.run(SPEC, ["verify-resources", *host_args, "--run-id", host_run.name]) == 0
    capsys.readouterr()
    for run in (dev_run, host_run):
        resources = run / "resources.md"
        resources.write_text(
            resources.read_text(encoding="utf-8").replace("description: ", "description: reference"), encoding="utf-8"
        )

    assert cli.main(["memorize", "commit", prepared["run_id"], "--json"]) == 0
    developer_result = json.loads(capsys.readouterr().out)
    assert host_cli.run(SPEC, ["commit", *host_args, "--run-id", host_run.name]) == 0
    assert "committed 2 recall file(s) and 1 resource(s)" in capsys.readouterr().out
    assert not dev_run.exists() and not host_run.exists()
    assert "other store only" in isolated_note.read_text(encoding="utf-8")
    assert cli.main(["memorize", "commit", isolated["run_id"], "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"recall_files": [], "resources": []}
    assert cli.main(["list-files", "--db", str(store), "--json"]) == 0
    expected = {(f["track"], f["name"], f["content"]) for f in developer_result["recall_files"]}
    assert {
        (f["track"], f["name"], f["content"]) for f in json.loads(capsys.readouterr().out)["recall_files"]
    } == expected

    monkeypatch.setenv("MEMU_DB", str(other_store))
    assert host_cli.run(SPEC, ["prepare", *host_args, "--session-dir", str(logs)]) == 0
    other_run = next((host / "runs").glob("run-*"))
    assert "other store only" in (other_run / "mirror/memory/notes.md").read_text(encoding="utf-8")
    assert "same-name update" in (host / "memory/notes.md").read_text(encoding="utf-8")
    monkeypatch.setenv("MEMU_DB", str(store))
    assert host_cli.run(SPEC, ["commit", *host_args, "--run-id", other_run.name]) != 0
    assert "another memory store" in capsys.readouterr().err


async def test_third_party_can_window_and_confirm_batches_in_one_user_scope(tmp_path: Path) -> None:
    backend = make_service({})
    for user in ("alice", "bob"):
        await backend.commit_results(
            user={"user_id": user}, recall_files=[{"name": "note", "content": f"original {user}"}]
        )
    workspace = MemorizeWorkspace(tmp_path / "run")
    session = MemorizeInput(
        items=[
            MessageInput(role="user", content="coffee " * 4000),
            ToolResultInput(content="verbose " * 5000),
            MessageInput(role="user", content="notes " * 4000),
        ]
    )
    prepared = await prepare_memorize(
        session, workspace, backend, verify_command="verify", user={"user_id": "alice"}, windowed=True
    )
    assert "original alice" in (workspace.mirror / "memory/note.md").read_text(encoding="utf-8")
    assert not (workspace.memory / "note.md").exists()
    assert "truncated" in prepared.transcript.skill_path.read_text(encoding="utf-8")
    assert "tool_result" not in prepared.transcript.memory_path.read_text(encoding="utf-8")
    batches = plan_memorize_batches(prepared)
    assert [batch.output_indices for batch in batches] == [(1,), (2,)]

    for index, batch in enumerate(batches, start=1):
        staged = workspace.memory / "note.md"
        staged.write_text(f"---\nname: note\n---\nupdated {index}", encoding="utf-8")
        result = await commit_memorize_batch(
            workspace, backend, batch=batch, num_outputs=len(prepared.transcripts), is_final_batch=index == len(batches)
        )
        assert result["recall_files"][0]["content"] == f"updated {index}"
        assert not (workspace.jobs / f"{index}.txt").exists()
    assert not workspace.active_run.exists()
    other = await backend.list_all_recall_files(where={"user_id": "bob"})
    assert [note["content"] for note in other["recall_files"]] == ["original bob"]
