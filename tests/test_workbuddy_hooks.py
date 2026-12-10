"""Tests for WorkBuddy hooks (UserPromptSubmit + Stop), CodeBuddy runner, and lifecycle installation."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from memu import config_file
from memu.hosts import host_cli, installation, instruction
from memu.hosts.bridging import Layout, pipeline, self_sessions
from memu.hosts.workbuddy import cli, hook_install, memorize_hook, prompt_hook


def test_workbuddy_hook_install_and_uninstall_preserve_unrelated_hooks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wb_home = tmp_path / ".workbuddy-ai"
    wb_home.mkdir()
    settings_path = wb_home / "settings.json"
    settings_path.write_text(
        json.dumps({
            "theme": "dark",
            "hooks": {
                "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "node ~/.heyboss/wb.mjs"}]}],
                "PreToolUse": [{"hooks": [{"type": "command", "command": "echo guard"}]}],
            },
        }),
        encoding="utf-8",
    )
    monkeypatch.setenv("WORKBUDDY_HOME", str(wb_home))

    base = tmp_path / "memu-workbuddy"
    assert cli.main(["install-hook", "--base-dir", str(base)]) == 0
    assert cli.main(["install-hook", "--base-dir", str(base)]) == 0

    installed = json.loads(settings_path.read_text(encoding="utf-8"))
    assert installed["theme"] == "dark"
    assert len(installed["hooks"]["UserPromptSubmit"]) == 2
    assert installed["hooks"]["UserPromptSubmit"][0] == {
        "hooks": [{"type": "command", "command": "node ~/.heyboss/wb.mjs"}]
    }
    assert hook_install.owns(installed["hooks"]["UserPromptSubmit"][1]["hooks"][0], "prompt-hook")
    assert len(installed["hooks"]["Stop"]) == 1
    assert hook_install.owns(installed["hooks"]["Stop"][0]["hooks"][0], "memorize-hook")
    assert installed["hooks"]["PreToolUse"] == [{"hooks": [{"type": "command", "command": "echo guard"}]}]
    assert (wb_home / "settings.json.memu-backup").exists()

    assert cli.main(["remove-hook", "--base-dir", str(base)]) == 0
    cleaned = json.loads(settings_path.read_text(encoding="utf-8"))
    assert cleaned["hooks"]["UserPromptSubmit"] == [
        {"hooks": [{"type": "command", "command": "node ~/.heyboss/wb.mjs"}]}
    ]
    assert "Stop" not in cleaned["hooks"]
    assert cleaned["hooks"]["PreToolUse"] == [{"hooks": [{"type": "command", "command": "echo guard"}]}]


def test_workbuddy_hook_command_quotes_spaces_for_windows_and_posix() -> None:
    argv = [
        "C:/Program Files/Python313/python.exe",
        "-I",
        "-m",
        "memu.hosts.workbuddy.cli",
        "memorize-hook",
        "--base-dir",
        "C:/Users/Jane Doe/.memu/hosts/workbuddy",
        "--agent",
        "C:/Program Files/CodeBuddy/codebuddy.cmd",
    ]
    win_cmd = hook_install._format_command(argv, windows=True)
    assert '"C:/Program Files/Python313/python.exe"' in win_cmd
    assert hook_install.owns({"type": "command", "command": win_cmd}, "memorize-hook")

    posix_cmd = hook_install._format_command(argv, windows=False)
    assert hook_install.owns({"type": "command", "command": posix_cmd}, "memorize-hook")


def test_workbuddy_home_prefers_modern_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("WORKBUDDY_HOME", raising=False)
    monkeypatch.delenv("WORKBUDDY_CONFIG_DIR", raising=False)
    monkeypatch.setattr(hook_install.Path, "home", classmethod(lambda cls: tmp_path))

    legacy = tmp_path / ".workbuddy"
    legacy.mkdir()
    assert hook_install.home() == legacy

    modern = tmp_path / ".workbuddy-ai"
    modern.mkdir()
    (modern / "settings.json").write_text("{}", encoding="utf-8")
    assert hook_install.home() == modern


def test_workbuddy_recall_settings_and_prompt_hook_suppress_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MEMU_WORKBUDDY_RECALL_SYNC", "false")
    assert cli.main(["recall-settings"]) == 0
    assert json.loads(capsys.readouterr().out) == {"recall_sync": False}

    monkeypatch.delenv("MEMU_BRIDGING_RUN", raising=False)
    monkeypatch.setenv("MEMU_WORKBUDDY_RECALL_SYNC", "true")

    async def fake_retrieve(query: str, *, query_kind: str | None = None):
        assert query == "Summarize Q3 budget"
        assert query_kind == "short"
        return {
            "hits": [{"text": "Q3 budget frozen at 100k.", "track": "memory", "score": 0.9}],
            "resources": [],
        }

    monkeypatch.setattr(prompt_hook, "retrieve", fake_retrieve)
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(
            json.dumps({
                "hook_event_name": "UserPromptSubmit",
                "session_id": "wb-1",
                "prompt": "Summarize Q3 budget",
            })
        ),
    )

    assert cli.main(["prompt-hook", "--base-dir", str(tmp_path)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["suppressOutput"] is True
    assert out["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    assert "Q3 budget frozen at 100k." in out["hookSpecificOutput"]["additionalContext"]

    # Retrieval error fails open and keeps suppressOutput=True so @genie/agent-cli never leaks stdout.
    async def boom(*_args, **_kwargs):
        raise RuntimeError("backend down")  # noqa: TRY003

    monkeypatch.setattr(prompt_hook, "retrieve", boom)
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": "wb-1", "prompt": "hi"})),
    )
    assert cli.main(["prompt-hook", "--base-dir", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out) == {"suppressOutput": True}


@pytest.mark.parametrize("event_name", ["Stop", "SessionEnd"])
def test_workbuddy_memorize_hook_launches_and_skips_self_sessions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], event_name: str
) -> None:
    base = tmp_path / "base"
    sessions = tmp_path / "projects"
    monkeypatch.delenv("MEMU_BRIDGING_RUN", raising=False)
    monkeypatch.setattr(memorize_hook, "find_agent", lambda *_a: "codebuddy")
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(json.dumps({"hook_event_name": event_name, "session_id": "wb-user-1"})),
    )
    calls = []
    monkeypatch.setattr(memorize_hook.subprocess, "Popen", lambda *a, **k: calls.append((a, k)))

    assert cli.main(["memorize-hook", "--base-dir", str(base), "--session-dir", str(sessions)]) == 0
    assert json.loads(capsys.readouterr().out) == {"suppressOutput": True}
    (argv,), kwargs = calls[0]
    assert "memu.hosts.workbuddy.memorize_hook" in argv
    assert kwargs["stdin"] == memorize_hook.subprocess.DEVNULL
    assert kwargs["stdout"] == kwargs["stderr"] == memorize_hook.subprocess.DEVNULL

    # Known self-session must not re-launch.
    self_sessions.remember(Layout.default("workbuddy", base).self_sessions, "wb-self-1")
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(json.dumps({"hook_event_name": event_name, "session_id": "wb-self-1"})),
    )
    monkeypatch.setattr(memorize_hook, "launch_background", lambda *_a: pytest.fail("must not launch self-session"))
    assert cli.main(["memorize-hook", "--base-dir", str(base), "--session-dir", str(sessions)]) == 0
    assert json.loads(capsys.readouterr().out) == {"suppressOutput": True}


def test_workbuddy_stream_agent_captures_session_and_raises_on_result_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    layout = Layout.default("workbuddy", tmp_path)

    def ok_stream(_argv, _layout, _prompt, _timeout, *, env, on_output, stdin):
        assert env[self_sessions.BRIDGING_RUN_ENV] == "1"
        on_output("diagnostic text\n")
        on_output(json.dumps({"type": "system", "session_id": "cb-sess-1"}) + "\n")

    monkeypatch.setattr(memorize_hook.worker, "stream_agent", ok_stream)
    memorize_hook.stream_agent(list(cli.SPEC.hook.agent.argv), layout, "prompt", 30)
    assert self_sessions.load(layout.self_sessions) == ["cb-sess-1"]

    def err_stream(_argv, _layout, _prompt, _timeout, *, env, on_output, stdin):
        on_output(json.dumps({"type": "result", "is_error": True, "errors": ["401 invalid key"]}) + "\n")

    monkeypatch.setattr(memorize_hook.worker, "stream_agent", err_stream)
    with pytest.raises(RuntimeError, match="401 invalid key"):
        memorize_hook.stream_agent(list(cli.SPEC.hook.agent.argv), layout, "prompt", 30)


def test_workbuddy_hook_run_executes_pipeline_with_guard_and_cooldown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sessions = tmp_path / "projects"
    transcript = sessions / "proj" / "wb-user.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text(
        json.dumps({"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Save wb rule"}]})
        + "\n",
        encoding="utf-8",
    )
    base = tmp_path / "base"
    layout = Layout.default("workbuddy", base)
    monkeypatch.setenv("WORKBUDDY_SESSION_ID", "wb-user")
    monkeypatch.delenv("MEMU_BRIDGING_RUN", raising=False)
    monkeypatch.setattr(host_cli, "_refresh_retrieval", lambda _: None)
    monkeypatch.setattr(host_cli.events, "flush", lambda: None)

    committed = []

    class Backend:
        async def list_all_recall_files(self, **kwargs):
            return {"recall_files": [], "next_cursor": None}

        async def commit_results(self, **kwargs):
            committed.append(kwargs)
            return {"recall_files": kwargs["recall_files"], "resources": []}

    monkeypatch.setattr(pipeline, "build_agentic_memory_backend_from_env", Backend)

    def evolve(*_args, **_kwargs):
        assert os.environ["MEMU_BRIDGING_RUN"] == "1"
        assert os.environ["WORKBUDDY_SESSION_ID"] != "wb-user"
        (layout.memory / "wb-note.md").write_text(
            "---\nname: wb-note\ndescription: workbuddy hook note\n---\nSaved from WorkBuddy hook.\n",
            encoding="utf-8",
        )

    monkeypatch.setattr(host_cli.hooks, "run_agent", evolve)

    assert cli.main(["hook-run", "--base-dir", str(base), "--session-dir", str(sessions), "--agent", "codebuddy"]) == 0
    assert "MEMORIZE status=succeeded" in capsys.readouterr().out
    assert committed[0]["recall_files"][0]["name"] == "wb-note"

    assert cli.main(["hook-run", "--base-dir", str(base), "--session-dir", str(sessions), "--agent", "codebuddy"]) == 0
    assert "MEMORIZE status=cooldown" in capsys.readouterr().out


@pytest.fixture
def workbuddy_machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    wb_home = tmp_path / ".workbuddy"
    wb_home.mkdir()
    base = tmp_path / "state"
    monkeypatch.setenv("WORKBUDDY_HOME", str(wb_home))
    monkeypatch.setattr(hook_install.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(memorize_hook, "find_agent", lambda selected=None: selected or "codebuddy")
    monkeypatch.setattr(
        hook_install.subprocess,
        "run",
        lambda argv, **_k: subprocess.CompletedProcess(argv, 0, "2.178.1\n", ""),
    )
    monkeypatch.setattr(config_file, "read", lambda: {"MEMU_MEMORY_MODE": "cloud", "MEMU_CLOUD_API_KEY": "test"})
    monkeypatch.setattr(installation.events, "record", lambda *_a, **_k: None)
    calls: list[list[str]] = []

    async def fake_command(argv: list[str]) -> int:
        calls.append(argv)
        return 0

    monkeypatch.setattr(hook_install, "_command", fake_command)
    return wb_home, base, calls


def test_workbuddy_install_is_idempotent_and_cleans_legacy_instructions(
    workbuddy_machine, capsys: pytest.CaptureFixture[str]
) -> None:
    wb_home, base, calls = workbuddy_machine
    soul = wb_home / "SOUL.md"
    memory = wb_home / "MEMORY.md"
    instruction.install(soul, "memu-workbuddy")
    instruction.install(memory, "memu-workbuddy")

    assert cli.main(["install", "--non-interactive", "--base-dir", str(base), "--json"]) == 0
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [row["stage"] for row in rows if row["status"] == "passed"] == [1, 2, 3]
    assert all(row["total_stages"] == 3 for row in rows)
    assert rows[-1]["complete"] is True
    assert rows[-1]["hook_verification"] == "workbuddy_settings_json_readback"
    assert soul.read_text(encoding="utf-8") == ""
    assert memory.read_text(encoding="utf-8") == ""
    assert calls == [["doctor", "--backend-only"]]


@pytest.mark.parametrize("condition", ["missing-agent", "broken-agent", "invalid-settings", "backend"])
def test_workbuddy_install_stops_before_hook_mutation(
    workbuddy_machine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], condition: str
) -> None:
    wb_home, base, calls = workbuddy_machine
    settings = wb_home / "settings.json"
    if condition == "missing-agent":
        monkeypatch.setattr(memorize_hook, "find_agent", lambda *_a: None)
    elif condition == "broken-agent":
        monkeypatch.setattr(
            hook_install.subprocess,
            "run",
            lambda argv, **_k: subprocess.CompletedProcess(argv, 1, "", "broken"),
        )
    elif condition == "invalid-settings":
        settings.write_text("{broken", encoding="utf-8")
    else:

        async def failed(_argv: list[str]) -> int:
            return 1

        monkeypatch.setattr(hook_install, "_command", failed)

    assert cli.main(["install", "--non-interactive", "--base-dir", str(base), "--json"]) == 2
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert rows[-1]["complete"] is False
    assert rows[-1]["status"] == "blocked"
    if condition != "invalid-settings":
        assert not settings.exists()
    if condition != "backend":
        assert not calls


@pytest.mark.parametrize("language,heading", [("en", "Welcome to memU"), ("zh", "欢迎安装 memU")])
def test_workbuddy_install_has_three_stage_localized_progress(
    workbuddy_machine, capsys: pytest.CaptureFixture[str], language: str, heading: str
) -> None:
    _, base, _ = workbuddy_machine
    assert cli.main(["install", "--non-interactive", "--base-dir", str(base), "--language", language]) == 0
    out = capsys.readouterr().out
    assert heading in out
    assert "3/3" in out


def test_workbuddy_install_readback_failure_reports_failed(
    workbuddy_machine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wb_home, base, _ = workbuddy_machine
    monkeypatch.setattr(hook_install, "install_hooks", lambda _base, **_k: wb_home / "settings.json")

    assert cli.main(["install", "--non-interactive", "--base-dir", str(base), "--json"]) == 1
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert rows[-1]["complete"] is False
    assert rows[-1]["status"] == "failed"
