"""Tests for Cursor hook installation, beforeSubmitPrompt retrieval, and detached memorization."""

from __future__ import annotations

import argparse
import io
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from memu import config_file
from memu.hosts import host_cli, installation
from memu.hosts.base import RecordKind
from memu.hosts.bridging import Layout, pipeline, self_sessions
from memu.hosts.bridging.transcripts import prepare_transcripts
from memu.hosts.cursor import cli, hook_install, memorize_hook, prompt_hook, submissions
from memu.hosts.cursor.sessions import CursorTranscriptSource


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
    assert hook_install.owns(installed["hooks"]["afterAgentResponse"][0], "memorize-hook")
    assert installed["hooks"]["afterFileEdit"] == [{"command": "node ~/.heyboss/cursor-hook.mjs"}]
    assert (cursor_home / "hooks.json.memu-backup").exists()

    assert cli.main(["remove-hook", "--base-dir", str(base)]) == 0
    cleaned = json.loads(hooks_file.read_text(encoding="utf-8"))
    assert cleaned["hooks"]["beforeSubmitPrompt"] == [{"command": "node ~/.heyboss/cursor-hook.mjs"}]
    assert "stop" not in cleaned["hooks"]
    assert "afterAgentResponse" not in cleaned["hooks"]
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


@pytest.mark.parametrize("status", ["completed", "aborted", "error"])
def test_cursor_hooks_confirm_user_submissions_even_when_recall_is_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], status: str
) -> None:
    prompt = "Use the revised schedule."
    transcript = tmp_path / "session.jsonl"
    event = {"conversation_id": "session", "generation_id": "submit", "transcript_path": str(transcript)}
    monkeypatch.delenv(self_sessions.BRIDGING_RUN_ENV, raising=False)
    monkeypatch.setenv("MEMU_CURSOR_RECALL_SYNC", "false")
    monkeypatch.setattr(memorize_hook, "launch_background", lambda _args: tmp_path / "unused.log")
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(
            json.dumps({
                **event,
                "hook_event_name": "beforeSubmitPrompt",
                "prompt": prompt,
            })
        ),
    )
    assert cli.main(["prompt-hook", "--base-dir", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out) == {"continue": True}

    [pending] = submissions.read_submissions(tmp_path, "session", transcript)
    assert pending.path.suffix == ".pending"
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({**event, "hook_event_name": "stop", "status": status})))
    assert cli.main(["memorize-hook", "--base-dir", str(tmp_path)]) == 0
    confirmed = list(submissions.read_submissions(tmp_path, "session", transcript))
    assert [(entry.path.suffix, entry.prompt) for entry in confirmed] == (
        [(".json", submissions.prompt_digest(prompt))] if status == "completed" else []
    )
    assert list(submissions.read_submissions(tmp_path, "session", tmp_path / "other.jsonl")) == []


def test_cursor_response_hook_schedules_native_processing_without_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv(self_sessions.BRIDGING_RUN_ENV, raising=False)
    monkeypatch.setattr(CursorTranscriptSource, "native_session_path", lambda *_: tmp_path / "session.sqlite")
    event = {"conversation_id": "session", "generation_id": "submit", "text": "The release is Friday."}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({**event, "hook_event_name": "afterAgentResponse"})))

    def launch(args: argparse.Namespace) -> Path:
        assert args.completion_session == "session"
        assert args.completion_receipt.suffix == ".response"
        return tmp_path / "worker.log"

    monkeypatch.setattr(memorize_hook, "launch_background", launch)
    assert cli.main(["memorize-hook", "--base-dir", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out) == {"log_path": str(tmp_path / "worker.log")}


@pytest.mark.parametrize("stopped", [False, True])
def test_cursor_export_response_tracks_the_same_submission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stopped: bool
) -> None:
    monkeypatch.delenv(self_sessions.BRIDGING_RUN_ENV, raising=False)
    monkeypatch.setattr(CursorTranscriptSource, "native_session_path", lambda *_: None)
    transcript = tmp_path / "chat.jsonl"
    event = {"conversation_id": "chat", "generation_id": "edit", "transcript_path": str(transcript)}
    submissions.record_prompt(tmp_path, event, "New date?")
    if stopped:
        submissions.finish_prompt(tmp_path, {**event, "status": "completed"})
    launched = []

    def launch(args: argparse.Namespace) -> Path:
        launched.append(args.completion_receipt)
        return tmp_path / "worker.log"

    monkeypatch.setattr(memorize_hook, "launch_background", launch)
    response = {**event, "hook_event_name": "afterAgentResponse", "text": "Tuesday."}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(response)))
    assert cli.main(["memorize-hook", "--base-dir", str(tmp_path)]) == 0
    [receipt] = launched
    assert receipt.suffix == (".json" if stopped else ".pending")
    assert not submissions.wait_for_transcript(receipt, "chat", timeout=0)
    transcript.write_text(
        '{"role":"user","message":{"content":"New date?"}}\n{"role":"assistant","message":{"content":"Tuesday."}}\n'
    )
    assert submissions.wait_for_transcript(receipt, "chat", timeout=0)


def test_cursor_stop_worker_waits_for_the_transcript_before_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = tmp_path / "project" / "agent-transcripts" / "session" / "session.jsonl"
    log.parent.mkdir(parents=True)
    prompt = "Use the revised schedule."
    user: dict[str, object] = {"role": "user", "message": {"content": prompt}}
    partial: dict[str, object] = {"role": "assistant", "message": {"content": "I will check the schedule."}}
    final: dict[str, object] = {"role": "assistant", "message": {"content": "The release is Friday."}}
    end: dict[str, object] = {"type": "turn_ended", "status": "success"}
    event = {"conversation_id": "session", "generation_id": "submit", "transcript_path": str(log)}
    out, manifest, pending = (tmp_path / name for name in ("out", "manifest.json", "pending.json"))
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)

    def write(*rows: dict[str, object]) -> None:
        log.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    write({"role": "user", "message": {"content": "The release is Monday."}}, partial, end)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    pending.replace(manifest)
    submissions.record_prompt(tmp_path, event, prompt)
    write(user, partial)
    receipt = submissions.finish_prompt(tmp_path, {**event, "status": "completed"})
    assert receipt is not None

    def flush(_delay: float) -> None:
        write(user, partial, final, end)

    def run(_spec: host_cli.HostSpec, _argv: list[str]) -> int:
        assert prepare_transcripts(source, out, manifest, 1, pending) == 1
        assert (out / "1.jsonl").read_text(encoding="utf-8").splitlines() == [
            json.dumps(record) for record in (user, partial, final)
        ]
        return 0

    monkeypatch.setattr(submissions.time, "sleep", flush)
    monkeypatch.setattr(host_cli, "run", run)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "worker",
            "--base-dir",
            str(tmp_path),
            "--session-dir",
            str(tmp_path),
            "--agent",
            "cursor-agent",
            "--log-path",
            str(tmp_path / "worker.log"),
            "--completion-receipt",
            str(receipt),
            "--completion-session",
            "session",
        ],
    )
    assert memorize_hook.main() == 0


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


def test_cursor_hook_command_quotes_spaces_for_windows_and_posix() -> None:
    argv = [
        "C:/Program Files/O'Reilly Python/python.exe",
        "-I",
        "-m",
        "memu.hosts.cursor.cli",
        "prompt-hook",
        "--base-dir",
        "C:/Users/Jane Doe/.memu/hosts/cursor",
    ]
    win_cmd = hook_install._format_command(argv, windows=True)
    assert win_cmd.startswith("& 'C:/Program Files/O''Reilly Python/python.exe'")
    assert hook_install.owns({"command": win_cmd}, "prompt-hook")

    posix_cmd = hook_install._format_command(argv, windows=False)
    assert not posix_cmd.startswith("& ")
    assert hook_install.owns({"command": posix_cmd}, "prompt-hook")


def test_cursor_prompt_hook_fails_open_when_retrieval_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("MEMU_BRIDGING_RUN", raising=False)
    monkeypatch.setenv("MEMU_CURSOR_RECALL_SYNC", "true")

    async def boom(*_args, **_kwargs):
        raise RuntimeError("backend unreachable")  # noqa: TRY003

    monkeypatch.setattr(prompt_hook, "retrieve", boom)
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(
            json.dumps({
                "hook_event_name": "beforeSubmitPrompt",
                "conversation_id": "conv-1",
                "prompt": "Check status",
            })
        ),
    )

    assert cli.main(["prompt-hook", "--base-dir", str(tmp_path)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"continue": True}
    traces = list((tmp_path / "log/hooks/retrieve").glob("*.json"))
    assert len(traces) == 1
    assert json.loads(traces[0].read_text(encoding="utf-8"))["status"] == "failed"


def test_cursor_stream_agent_records_emitted_session_ids(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    layout = Layout.default("cursor", tmp_path)
    assert "--output-format" in cli.SPEC.hook.agent.argv
    assert "stream-json" in cli.SPEC.hook.agent.argv

    def fake_stream(argv, received_layout, prompt, timeout, *, env, on_output, stdin):
        assert env[self_sessions.BRIDGING_RUN_ENV] == "1"
        on_output("non-json diagnostic line\n")
        on_output(json.dumps({"type": "system", "session_id": "cursor-cli-sess-1"}) + "\n")
        on_output(json.dumps({"type": "result", "conversation_id": "cursor-cli-sess-2"}) + "\n")

    monkeypatch.setattr(memorize_hook.worker, "stream_agent", fake_stream)
    memorize_hook.stream_agent(list(cli.SPEC.hook.agent.argv), layout, "mine prompt", 30)

    assert self_sessions.load(layout.self_sessions) == ["cursor-cli-sess-1", "cursor-cli-sess-2"]


def test_cursor_composer_state_db_discovery_and_incremental_prepare(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    projects = tmp_path / "projects"
    cli_transcript = projects / "proj-a" / "agent-transcripts" / "cli-1" / "cli-1.jsonl"
    cli_transcript.parent.mkdir(parents=True)
    cli_transcript.write_text(
        json.dumps({"role": "user", "message": {"content": [{"type": "text", "text": "CLI note"}]}}) + "\n",
        encoding="utf-8",
    )
    os.utime(cli_transcript, (1_700_000_000, 1_700_000_000))

    db_path = tmp_path / "CursorUser" / "globalStorage" / "state.vscdb"
    db_path.parent.mkdir(parents=True)
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE cursorDiskKV (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute(
            "INSERT INTO cursorDiskKV (key, value) VALUES (?, ?)",
            (
                "composerData:comp-1",
                json.dumps({
                    "composerId": "comp-1",
                    "createdAt": 1_700_000_100_000,
                    "lastUpdatedAt": 1_700_000_200_000,
                    "fullConversationHeadersOnly": [
                        {"bubbleId": "b1"},
                        {"bubbleId": "b-empty"},
                        {"bubbleId": "b2"},
                        {"bubbleId": "b3"},
                    ],
                }),
            ),
        )
        conn.execute(
            "INSERT INTO cursorDiskKV (key, value) VALUES (?, ?)",
            (
                "bubbleId:comp-1:b1",
                json.dumps({"type": 1, "text": "Remember IDE rule", "createdAt": 1_700_000_100_000}),
            ),
        )
        conn.execute(
            "INSERT INTO cursorDiskKV (key, value) VALUES (?, ?)",
            ("bubbleId:comp-1:b-empty", json.dumps({"type": 2, "text": "   "})),
        )
        conn.execute(
            "INSERT INTO cursorDiskKV (key, value) VALUES (?, ?)",
            (
                "bubbleId:comp-1:b2",
                json.dumps({"type": 2, "toolFormerData": {"name": "read_file", "rawArgs": {"path": "a.py"}}}),
            ),
        )
        conn.execute(
            "INSERT INTO cursorDiskKV (key, value) VALUES (?, ?)",
            ("bubbleId:comp-1:b3", json.dumps({"type": 2, "text": "Saved the rule."})),
        )
        conn.commit()

    monkeypatch.setenv("CURSOR_STATE_DB", str(db_path))
    source = CursorTranscriptSource(projects)
    discovered = source.discover()
    assert len(discovered) == 2
    assert source.session_id(discovered[0]) == "comp-1"
    assert source.scan_region(discovered[0]) == "composer"
    assert source.key(discovered[0]) == "composer/comp-1"
    assert source.session_id(discovered[1]) == "cli-1"
    assert source.scan_region(discovered[1]) == "agent-transcripts"

    records = source.read_records(discovered[0])
    assert [source.classify(rec) for rec in records] == [
        RecordKind.MESSAGE,
        RecordKind.TOOL,
        RecordKind.MESSAGE,
    ]
    assert source.timestamp(records[0]) is not None

    out_dir = tmp_path / "prepared"
    pending = tmp_path / "pending.json"
    assert prepare_transcripts(source, out_dir, tmp_path / "manifest.json", 10, pending) == 2
    staged = json.loads(pending.read_text(encoding="utf-8"))
    assert staged["composer/comp-1"]["lines"] == 3


@pytest.fixture
def cursor_machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cursor_home = tmp_path / ".cursor"
    cursor_home.mkdir()
    base = tmp_path / "state"
    monkeypatch.setenv("CURSOR_HOME", str(cursor_home))
    monkeypatch.setattr(hook_install.shutil, "which", lambda _: "cursor-agent")
    monkeypatch.setattr(
        hook_install.subprocess,
        "run",
        lambda *_a, **_k: subprocess.CompletedProcess(["cursor-agent", "--version"], 0, "2026.08.11\n", ""),
    )
    monkeypatch.setattr(config_file, "read", lambda: {"MEMU_MEMORY_MODE": "cloud", "MEMU_CLOUD_API_KEY": "test"})
    monkeypatch.setattr(installation.events, "record", lambda *_a, **_k: None)
    calls: list[list[str]] = []

    async def fake_command(argv: list[str]) -> int:
        calls.append(argv)
        return 0

    monkeypatch.setattr(hook_install, "_command", fake_command)
    return cursor_home, base, calls


def test_cursor_install_is_idempotent_and_preserves_unrelated_hooks(
    cursor_machine, capsys: pytest.CaptureFixture[str]
) -> None:
    cursor_home, base, calls = cursor_machine
    hooks_file = cursor_home / "hooks.json"
    hooks_file.write_text(
        json.dumps({"version": 1, "hooks": {"afterFileEdit": [{"command": "node other.mjs"}]}}),
        encoding="utf-8",
    )

    assert cli.main(["install", "--non-interactive", "--base-dir", str(base), "--json"]) == 0
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [row["stage"] for row in rows if row["status"] == "passed"] == [1, 2, 3]
    assert all(row["total_stages"] == 3 for row in rows)
    assert rows[-1]["complete"] is True
    assert rows[-1]["hook_verification"] == "cursor_hooks_json_readback"
    assert rows[-1]["hooks_path"] == str(hooks_file)
    installed = json.loads(hooks_file.read_text(encoding="utf-8"))
    assert installed["hooks"]["afterFileEdit"] == [{"command": "node other.mjs"}]
    assert hook_install.owns(installed["hooks"]["beforeSubmitPrompt"][0], "prompt-hook")
    assert hook_install.owns(installed["hooks"]["stop"][0], "memorize-hook")
    assert calls == [["doctor", "--backend-only"]]


@pytest.mark.parametrize("condition", ["missing-agent", "broken-agent", "invalid-hooks", "backend"])
def test_cursor_install_stops_before_hook_mutation(
    cursor_machine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], condition: str
) -> None:
    cursor_home, base, calls = cursor_machine
    hooks_file = cursor_home / "hooks.json"
    if condition == "missing-agent":
        monkeypatch.setattr(hook_install.shutil, "which", lambda _: None)
    elif condition == "broken-agent":
        monkeypatch.setattr(
            hook_install.subprocess,
            "run",
            lambda *_a, **_k: subprocess.CompletedProcess(["cursor-agent", "--version"], 1, "", "broken"),
        )
    elif condition == "invalid-hooks":
        hooks_file.write_text("{not-valid-json", encoding="utf-8")
    else:

        async def failed(argv: list[str]) -> int:
            return 1

        monkeypatch.setattr(hook_install, "_command", failed)

    assert cli.main(["install", "--non-interactive", "--base-dir", str(base), "--json"]) == 2
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert rows[-1]["complete"] is False
    assert rows[-1]["status"] == "blocked"
    if condition != "invalid-hooks":
        assert not hooks_file.exists()
    if condition != "backend":
        assert not calls


@pytest.mark.parametrize("language,heading", [("en", "Welcome to memU"), ("zh", "欢迎安装 memU")])
def test_cursor_install_has_three_stage_localized_progress(
    cursor_machine, capsys: pytest.CaptureFixture[str], language: str, heading: str
) -> None:
    _, base, _ = cursor_machine
    assert cli.main(["install", "--non-interactive", "--base-dir", str(base), "--language", language]) == 0
    out = capsys.readouterr().out
    assert heading in out
    assert "3/3" in out


def test_cursor_install_readback_failure_reports_failed(
    cursor_machine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cursor_home, base, _ = cursor_machine
    hooks_file = cursor_home / "hooks.json"
    monkeypatch.setattr(hook_install, "install_hooks", lambda _base: hooks_file)

    assert cli.main(["install", "--non-interactive", "--base-dir", str(base), "--json"]) == 1
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert rows[-1]["complete"] is False
    assert rows[-1]["status"] == "failed"
