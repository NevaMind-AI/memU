from __future__ import annotations

import io
import json
import shlex
from pathlib import Path
from typing import Any

import pytest

from memu import cli
from memu.app.memorize.lifecycle import PreparedMemorizeRun
from memu.app.memorize.materialize import MaterializedConversation
from tests.test_agentic import FakeEmbeddingClient


@pytest.fixture(autouse=True)
def isolated_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "MEMORIZE_WORKSPACE", str(tmp_path / "developer"))


def _payload() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "items": [{"type": "message", "role": "user", "content": "Remember this"}],
    }


def _prepared(
    workspace: Any, jobs: tuple[str, ...] = ("1.txt", "2.txt", "3.txt"), *, num_sessions: int = 1
) -> PreparedMemorizeRun:
    transcripts = [
        MaterializedConversation(
            memory_path=workspace.input / f"{index}.jsonl",
            skill_path=workspace.input / f"{index}_full.jsonl",
        )
        for index in range(1, num_sessions + 1)
    ]
    return PreparedMemorizeRun(
        transcript=transcripts,
        jobs=[workspace.jobs / name for name in jobs],
    )


def test_parser_covers_memorize_actions() -> None:
    parser = cli.build_parser()
    for argv in (
        ["memorize", "prepare", "input.json"],
        ["memorize", "commit", "run-test"],
        ["memorize", "verify-resources", "run-test"],
        ["memorize", "discard", "run-test"],
    ):
        assert callable(parser.parse_args(argv).handler)

    for action in ("commit", "verify-resources", "discard"):
        with pytest.raises(SystemExit):
            parser.parse_args(["memorize", action])

    with pytest.raises(SystemExit):
        parser.parse_args(["memorize", "commit", "--workspace", "custom"])


def test_prepare_allocates_workspace_and_prints_agent_handoff(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    payload = tmp_path / "input.json"
    payload.write_text(json.dumps(_payload()), encoding="utf-8")
    workspace = tmp_path / "developer"
    backend = object()
    received: dict[str, Any] = {}

    async def fake_prepare(memorize_input: Any, prepared_workspace: Any, selected_backend: Any, **kwargs: Any) -> Any:
        received.update({
            "input": memorize_input,
            "workspace": prepared_workspace,
            "backend": selected_backend,
            **kwargs,
        })
        return _prepared(prepared_workspace)

    monkeypatch.setattr(cli, "MEMORIZE_WORKSPACE", str(workspace))
    monkeypatch.setattr(cli, "_build_backend", lambda _args: backend)
    monkeypatch.setattr(cli, "prepare_memorize", fake_prepare)

    assert cli.main(["memorize", "prepare", str(payload)]) == 0

    assert received["input"][0].items[0].content == "Remember this"
    assert received["workspace"].base.parent == workspace / "runs"
    workspace = received["workspace"].base
    assert workspace.is_dir()
    assert received["backend"] is backend
    assert received["verify_command"] == f"memu memorize verify-resources {workspace.name}"
    output = capsys.readouterr().out
    assert "prepared developer session" in output
    assert "3 job(s)" in output
    assert "run one external agent session with this prompt:" in output
    assert "1. " + str(workspace / "jobs" / "1.txt") in output
    assert "2. " + str(workspace / "jobs" / "2.txt") in output
    assert "3. " + str(workspace / "jobs" / "3.txt") in output
    assert "Do not parallelize, skip, or reorder jobs" in output
    assert "Do not run `memu memorize commit`" in output
    assert "after the agent reports success, run:" in output
    assert "memu memorize commit" in output


def test_prepare_reads_stdin_and_prints_machine_handoff(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workspace = tmp_path / "workspace"

    async def fake_prepare(_memorize_input: Any, prepared_workspace: Any, _backend: Any, **_kwargs: Any) -> Any:
        return _prepared(prepared_workspace, ("1.txt",))

    monkeypatch.setattr(cli.sys, "stdin", io.StringIO(json.dumps(_payload())))
    monkeypatch.setattr(cli, "MEMORIZE_WORKSPACE", str(workspace))
    monkeypatch.setattr(cli, "_build_backend", lambda _args: object())
    monkeypatch.setattr(cli, "prepare_memorize", fake_prepare)

    assert cli.main(["memorize", "prepare", "-", "--json"]) == 0

    output = json.loads(capsys.readouterr().out)
    assert Path(output["workspace"]).parent == workspace / "runs"
    workspace = Path(output["workspace"])
    assert output == {
        "run_id": workspace.name,
        "workspace": str(workspace),
        "transcript": {
            "memory_path": str(workspace / "input" / "1.jsonl"),
            "skill_path": str(workspace / "input" / "1_full.jsonl"),
        },
        "jobs": [str(workspace / "jobs" / "1.txt")],
        "executor_prompt": (
            "Process this prepared memU self-evolve run in one agent session.\n"
            "Read and carry out every job file below in the listed order:\n"
            f"1. {workspace / 'jobs' / '1.txt'}\n"
            "Run one job at a time. Do not parallelize, skip, or reorder jobs. "
            "If any job fails, stop and report failure. Do not run `memu memorize commit`. "
            "Report success only after every job has completed."
        ),
        "next_command": f"memu memorize commit {workspace.name}",
    }


@pytest.mark.parametrize("num_sessions", [2, 10])
def test_prepare_multiple_files_passes_all_sessions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], num_sessions: int
) -> None:
    payloads = [tmp_path / f"{index}.json" for index in range(num_sessions)]
    for index, payload in enumerate(payloads):
        payload.write_text(
            json.dumps(_payload() | {"items": [{"type": "message", "role": "user", "content": str(index)}]}),
            encoding="utf-8",
        )
    received: dict[str, Any] = {}

    async def fake_prepare(inputs: Any, workspace: Any, _backend: Any, **_kwargs: Any) -> Any:
        received["inputs"] = inputs
        return _prepared(
            workspace, tuple(f"{index}.txt" for index in range(1, num_sessions * 2 + 2)), num_sessions=num_sessions
        )

    monkeypatch.setattr(cli, "MEMORIZE_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setattr(cli, "_build_backend", lambda _args: object())
    monkeypatch.setattr(cli, "prepare_memorize", fake_prepare)

    assert cli.main(["memorize", "prepare", *(str(path) for path in payloads), "--json"]) == 0
    assert [item.items[0].content for item in received["inputs"]] == [str(index) for index in range(num_sessions)]
    output = json.loads(capsys.readouterr().out)
    workspace = Path(output["workspace"])
    assert workspace.parent == tmp_path / "workspace" / "runs"
    assert "transcript" not in output
    assert output["transcripts"] == [
        {
            "memory_path": str(workspace / "input" / f"{index}.jsonl"),
            "skill_path": str(workspace / "input" / f"{index}_full.jsonl"),
        }
        for index in range(1, num_sessions + 1)
    ]
    assert [Path(path).name for path in output["jobs"]] == [f"{index}.txt" for index in range(1, num_sessions * 2 + 2)]


def test_executor_prompt_preserves_returned_job_order(tmp_path: Path) -> None:
    workspace = cli.MemorizeWorkspace(tmp_path / "workspace")
    prepared = _prepared(workspace, ("8.txt", "3.txt", "11.txt"))

    prompt = cli._memorize_executor_prompt(prepared)

    assert prompt.index(f"1. {workspace.jobs / '8.txt'}") < prompt.index(f"2. {workspace.jobs / '3.txt'}")
    assert prompt.index(f"2. {workspace.jobs / '3.txt'}") < prompt.index(f"3. {workspace.jobs / '11.txt'}")


def test_prepare_next_command_targets_allocated_run(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def fake_prepare(_memorize_input: Any, workspace: Any, _backend: Any, **_kwargs: Any) -> Any:
        return _prepared(workspace, ())

    monkeypatch.setattr(cli.sys, "stdin", io.StringIO(json.dumps(_payload())))
    monkeypatch.setattr(cli, "_build_backend", lambda _args: object())
    monkeypatch.setattr(cli, "prepare_memorize", fake_prepare)

    assert cli.main(["memorize", "prepare", "-", "--json"]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["next_command"] == f"memu memorize commit {output['run_id']}"


@pytest.mark.parametrize("as_json", [True, False])
@pytest.mark.parametrize("selection", [[], ["--only", "memory"]])
def test_prepare_commit_uses_the_prepared_database(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    as_json: bool,
    selection: list[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MEMU_MEMORY_MODE", "local")
    monkeypatch.setenv("MEMU_DB", str(tmp_path / "default.db"))
    monkeypatch.setattr("memu.app.service.build_embedding_client", lambda _cfg: FakeEmbeddingClient())
    chosen = tmp_path / "my notes.db"
    for db, content in [(chosen, "original"), (tmp_path / "default.db", "keep")]:
        data = {"recall_files": [{"name": "note", "content": content}]}
        monkeypatch.setattr(cli.sys, "stdin", io.StringIO(json.dumps(data)))
        assert cli.main(["commit", "-", "--db", str(db)]) == 0
    capsys.readouterr()

    monkeypatch.setattr(cli.sys, "stdin", io.StringIO(json.dumps(_payload())))
    target = chosen.name if as_json else f"sqlite:///{chosen.name}"
    assert cli.main(["memorize", "prepare", "-", "--db", target, *selection, *(["--json"] if as_json else [])]) == 0
    output = capsys.readouterr().out
    command = json.loads(output)["next_command"] if as_json else output.splitlines()[-1]
    note = next((tmp_path / "developer" / "runs").glob("*/memory/note.md"))
    assert "original" in note.read_text(encoding="utf-8")
    note.write_text("---\nname: note\n---\nedited", encoding="utf-8")

    monkeypatch.chdir(tmp_path / "developer")
    assert cli.main(shlex.split(command)[1:]) == 0
    capsys.readouterr()
    for db, expected in [(chosen, "edited"), (tmp_path / "default.db", "keep")]:
        assert cli.main(["list-files", "--db", str(db), "--json"]) == 0
        assert json.loads(capsys.readouterr().out)["recall_files"][0]["content"] == expected


def test_prepare_missing_file_reports_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["memorize", "prepare", "/definitely/not/input.json"]) == 2
    assert "no such file" in capsys.readouterr().err


def test_prepare_rejects_more_than_ten_payloads(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["memorize", "prepare", *("-" for _ in range(11))]) == 2
    assert "at most 10" in capsys.readouterr().err


def test_prepare_invalid_input_reports_validation_error(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    payload = tmp_path / "invalid.json"
    payload.write_text(json.dumps({"items": []}), encoding="utf-8")

    assert cli.main(["memorize", "prepare", str(payload)]) == 1
    assert "at least 1 item" in capsys.readouterr().err


def test_commit_uses_selected_backend_and_run_workspace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workspace = tmp_path / "workspace"
    backend = object()
    received: dict[str, Any] = {}

    async def fake_commit(selected_workspace: Any, selected_backend: Any) -> dict[str, Any]:
        received.update({"workspace": selected_workspace, "backend": selected_backend})
        return {
            "recall_files": [{"track": "memory", "name": "profile"}],
            "resources": [{"url": "/workspace/notes.md"}],
        }

    monkeypatch.setattr(cli, "MEMORIZE_WORKSPACE", str(workspace))
    workspace = workspace / "runs" / "run-test"
    workspace.mkdir(parents=True)
    monkeypatch.setattr(cli, "_build_backend", lambda _args: backend)
    monkeypatch.setattr(cli, "commit_memorize", fake_commit)

    assert cli.main(["memorize", "commit", "run-test"]) == 0
    assert not workspace.exists()
    assert received == {"workspace": cli.MemorizeWorkspace(workspace), "backend": backend}
    output = capsys.readouterr().out
    assert "committed 1 recall file(s) and 1 resource(s)" in output
    assert "memory/profile" in output


def test_verify_resources_uses_run_workspace_without_backend(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workspace = tmp_path / "workspace"
    received: tuple[Path, Path] | None = None

    def fake_verify(log: Path, resources: Path) -> int:
        nonlocal received
        received = (log, resources)
        return 2

    monkeypatch.setattr(cli, "MEMORIZE_WORKSPACE", str(workspace))
    workspace = workspace / "runs" / "run-test"
    workspace.mkdir(parents=True)
    (workspace / ".memorize_run.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(cli, "verify_resource_log", fake_verify)
    monkeypatch.setattr(cli, "_build_backend", lambda _args: pytest.fail("verifier must not build a backend"))

    assert cli.main(["memorize", "verify-resources", "run-test"]) == 0
    assert received == (workspace / ".resource.tmp", workspace / "resources.md")
    assert "verified 2 resource(s)" in capsys.readouterr().out
