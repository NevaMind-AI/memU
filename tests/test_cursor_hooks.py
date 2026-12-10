"""Tests for Cursor hook installation, beforeSubmitPrompt retrieval, and detached memorization."""

from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path

import pytest

from memu.hosts import host_cli
from memu.hosts.bridging import Layout, pipeline
from memu.hosts.cursor import cli, hook_install, memorize_hook, prompt_hook


def test_cursor_hook_install_and_uninstall_preserve_unrelated_hooks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cursor_home = tmp_path / ".cursor"
    cursor_home.mkdir()
    hooks_file = cursor_home / "hooks.json"
    hooks_file.write_text(
        json.dumps({
            "version": 1,
            "hooks": {
                "beforeSubmitPrompt": [{"command": "node ~/.heyboss/cursor-hook.mjs"}],
                "afterFileEdit": [{"command": "node ~/.heyboss/cursor-hook.mjs"}],
            },
        }),
        encoding="utf-8",
    )
    monkeypatch.setenv("CURSOR_HOME", str(cursor_home))

    base = tmp_path / "memu-cursor"
    assert cli.main(["install-hook", "--base-dir", str(base)]) == 0
    assert cli.main(["install-hook", "--base-dir", str(base)]) == 0

    installed = json.loads(hooks_file.read_text(encoding="utf-8"))
    assert installed["version"] == 1
    assert len(installed["hooks"]["beforeSubmitPrompt"]) == 2
    assert installed["hooks"]["beforeSubmitPrompt"][0] == {"command": "node ~/.heyboss/cursor-hook.mjs"}
    assert hook_install.owns(installed["hooks"]["beforeSubmitPrompt"][1], "prompt-hook")
    assert len(installed["hooks"]["stop"]) == 1
    assert hook_install.owns(installed["hooks"]["stop"][0], "memorize-hook")
    assert installed["hooks"]["afterFileEdit"] == [{"command": "node ~/.heyboss/cursor-hook.mjs"}]
    assert (cursor_home / "hooks.json.memu-backup").exists()

    assert cli.main(["remove-hook", "--base-dir", str(base)]) == 0
    cleaned = json.loads(hooks_file.read_text(encoding="utf-8"))
    assert cleaned["hooks"]["beforeSubmitPrompt"] == [{"command": "node ~/.heyboss/cursor-hook.mjs"}]
    assert "stop" not in cleaned["hooks"]
    assert cleaned["hooks"]["afterFileEdit"] == [{"command": "node ~/.heyboss/cursor-hook.mjs"}]


def test_cursor_recall_settings_respects_env(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MEMU_CURSOR_RECALL_SYNC", "false")
    assert cli.main(["recall-settings"]) == 0
    assert json.loads(capsys.readouterr().out) == {"recall_sync": False}

    monkeypatch.setenv("MEMU_CURSOR_RECALL_SYNC", "true")
    assert cli.main(["recall-settings"]) == 0
    assert json.loads(capsys.readouterr().out) == {"recall_sync": True}


def test_cursor_prompt_hook_returns_context_when_recall_sync_enabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("MEMU_BRIDGING_RUN", raising=False)
    monkeypatch.setenv("MEMU_CURSOR_RECALL_SYNC", "true")

    async def fake_retrieve(query: str, *, query_kind: str | None = None):
        assert query == "What is our deployment branch?"
        assert query_kind == "short"
        return {
            "hits": [{"text": "Deploy from main.", "track": "memory", "score": 0.9}],
            "resources": [],
        }

    monkeypatch.setattr(prompt_hook, "retrieve", fake_retrieve)
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(
            json.dumps({
                "hook_event_name": "beforeSubmitPrompt",
                "conversation_id": "conv-1",
                "prompt": "What is our deployment branch?",
            })
        ),
    )

    assert cli.main(["prompt-hook", "--base-dir", str(tmp_path)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["continue"] is True
    assert "Deploy from main." in out["additional_context"]
    traces = list((tmp_path / "log/hooks/retrieve").glob("*.json"))
    assert len(traces) == 1
    assert json.loads(traces[0].read_text(encoding="utf-8"))["status"] == "context_returned"


def test_cursor_prompt_hook_skips_retrieval_when_recall_sync_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("MEMU_BRIDGING_RUN", raising=False)
    monkeypatch.setenv("MEMU_CURSOR_RECALL_SYNC", "false")

    async def fail_retrieve(*_args, **_kwargs):
        pytest.fail("retrieve must not be called when recall_sync is false")

    monkeypatch.setattr(prompt_hook, "retrieve", fail_retrieve)
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(
            json.dumps({
                "hook_event_name": "beforeSubmitPrompt",
                "conversation_id": "conv-1",
                "prompt": "What is our deployment branch?",
            })
        ),
    )

    assert cli.main(["prompt-hook", "--base-dir", str(tmp_path)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"continue": True}
    traces = list((tmp_path / "log/hooks/retrieve").glob("*.json"))
    assert json.loads(traces[0].read_text(encoding="utf-8"))["status"] == "sync_disabled"


@pytest.mark.parametrize("event_name", ["stop", "sessionEnd"])
def test_cursor_memorize_hook_launches_detached_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], event_name: str
) -> None:
    monkeypatch.delenv("MEMU_BRIDGING_RUN", raising=False)
    monkeypatch.setattr(memorize_hook.shutil, "which", lambda _: "cursor-agent")
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(json.dumps({"hook_event_name": event_name, "conversation_id": "conv-123"})),
    )
    calls = []
    monkeypatch.setattr(memorize_hook.subprocess, "Popen", lambda *a, **k: calls.append((a, k)))

    assert (
        cli.main(["memorize-hook", "--base-dir", str(tmp_path / "base"), "--session-dir", str(tmp_path / "proj")]) == 0
    )
    result = json.loads(capsys.readouterr().out)
    assert result["log_path"].endswith(".log")
    (argv,), kwargs = calls[0]
    assert "memu.hosts.cursor.memorize_hook" in argv
    assert kwargs["stdin"] == memorize_hook.subprocess.DEVNULL
    assert kwargs["stdout"] == kwargs["stderr"] == memorize_hook.subprocess.DEVNULL


def test_cursor_hook_run_executes_pipeline_with_guard_and_cooldown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sessions = tmp_path / "projects"
    transcript = sessions / "my-proj" / "agent-transcripts" / "conv-user" / "conv-user.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text(
        json.dumps({"role": "user", "message": {"content": [{"type": "text", "text": "Remember this"}]}}) + "\n",
        encoding="utf-8",
    )
    base = tmp_path / "base"
    layout = Layout.default("cursor", base)
    monkeypatch.setenv("CURSOR_CONVERSATION_ID", "conv-user")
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
        assert os.environ["CURSOR_CONVERSATION_ID"] != "conv-user"
        (layout.memory / "note.md").write_text(
            "---\nname: note\ndescription: cursor hook note\n---\nSaved from hook.\n",
            encoding="utf-8",
        )

    monkeypatch.setattr(host_cli.hooks, "run_agent", evolve)

    assert (
        cli.main(["hook-run", "--base-dir", str(base), "--session-dir", str(sessions), "--agent", "cursor-agent"]) == 0
    )
    assert "MEMORIZE status=succeeded" in capsys.readouterr().out
    assert committed[0]["recall_files"][0]["name"] == "note"

    # Second immediate call hits the 30-minute cooldown.
    assert (
        cli.main(["hook-run", "--base-dir", str(base), "--session-dir", str(sessions), "--agent", "cursor-agent"]) == 0
    )
    assert "MEMORIZE status=cooldown" in capsys.readouterr().out
