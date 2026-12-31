"""Tests for OpenClaw plugin hooks (before_prompt_build + agent_end) and lifecycle installation."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from memu import config_file
from memu.hosts import host_cli, installation, instruction
from memu.hosts.bridging import Layout, pipeline
from memu.hosts.openclaw import cli, hook_install, memorize_hook, prompt_hook


def test_openclaw_plugin_install_and_uninstall_preserve_unrelated_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    openclaw_home = tmp_path / ".openclaw"
    openclaw_home.mkdir()
    config_path = openclaw_home / "openclaw.json"
    config_path.write_text(
        json.dumps({
            "plugins": {
                "enabled": True,
                "allow": ["memory-core"],
                "entries": {"memory-core": {"enabled": True}},
            },
            "hooks": {
                "internal": {
                    "enabled": True,
                    "entries": {"heyboss": {"enabled": True}, "memu": {"enabled": True}},
                }
            },
        }),
        encoding="utf-8",
    )
    legacy_hook = openclaw_home / "hooks" / "memu"
    legacy_hook.mkdir(parents=True)
    (legacy_hook / "handler.js").write_text("// memU managed OpenClaw hook.\n", encoding="utf-8")

    monkeypatch.setenv("OPENCLAW_STATE_DIR", str(openclaw_home))
    monkeypatch.setattr(hook_install.shutil, "which", lambda _name: None)

    base = tmp_path / "memu-openclaw"
    session_dir = openclaw_home / "agents"
    assert cli.main(["install-hook", "--base-dir", str(base), "--session-dir", str(session_dir)]) == 0

    plugin_dir = openclaw_home / "extensions" / "memu"
    manifest = json.loads((plugin_dir / "openclaw.plugin.json").read_text(encoding="utf-8"))
    package_json = json.loads((plugin_dir / "package.json").read_text(encoding="utf-8"))
    index_js = (plugin_dir / "index.js").read_text(encoding="utf-8")
    assert manifest["id"] == "memu"
    assert "kind" not in manifest
    assert package_json["openclaw"]["extensions"] == ["./index.js"]
    assert index_js.startswith(hook_install.PLUGIN_MARKER)
    assert "before_prompt_build" in index_js
    assert "agent_end" in index_js
    assert not legacy_hook.exists()

    config = json.loads(config_path.read_text(encoding="utf-8"))
    assert config["plugins"]["allow"] == ["memory-core", "memu"]
    assert config["plugins"]["entries"]["memory-core"] == {"enabled": True}
    assert config["plugins"]["entries"]["memu"] == {"enabled": True}
    assert config["hooks"]["internal"]["entries"] == {"heyboss": {"enabled": True}}

    # Add legacy retrieval instruction + skill and verify uninstall removes plugin + owned instructions.
    rules = openclaw_home / "workspace" / "AGENTS.md"
    instruction.install(rules, "memu-openclaw", skill=True)
    instruction.install_skill(openclaw_home / "skills", "memu-openclaw")

    assert cli.main(["uninstall"]) == 0
    assert not plugin_dir.exists()
    assert not instruction.skill_path(openclaw_home / "skills").exists()
    assert rules.read_text(encoding="utf-8") == ""
    cleaned_cfg = json.loads(config_path.read_text(encoding="utf-8"))
    assert cleaned_cfg["plugins"]["allow"] == ["memory-core"]
    assert cleaned_cfg["plugins"]["entries"] == {"memory-core": {"enabled": True}}
    assert cleaned_cfg["hooks"]["internal"]["entries"] == {"heyboss": {"enabled": True}}


def test_remove_hook_leaves_unrelated_directories_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENCLAW_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(hook_install, "_toggle_openclaw_config", lambda **_: pytest.fail("unexpected config edit"))
    plugin = tmp_path / "extensions" / "memu"
    plugin.mkdir(parents=True)
    (plugin / "notes.txt").write_text("notes", encoding="utf-8")
    legacy = tmp_path / "hooks" / "memu"
    legacy.mkdir(parents=True)
    (legacy / "HOOK.md").write_text("---\nname: memu-local\n---\n", encoding="utf-8")
    (legacy / "handler.js").write_text("// local", encoding="utf-8")

    assert hook_install.remove_hook() == 0
    assert (plugin / "notes.txt").read_text(encoding="utf-8") == "notes"
    assert (legacy / "handler.js").read_text(encoding="utf-8") == "// local"


def _assert_removed(command: str, retained: list[Path], capsys: pytest.CaptureFixture[str]) -> None:
    args = ["uninstall", "--json"] if command == "json" else [command]
    assert cli.main(args) == 0
    output = capsys.readouterr()
    if command == "json":
        result = json.loads(output.out)
        assert result["status"] == "passed"
        assert result["removed"] == 1
        assert result["retained"] == [str(path) for path in retained]
    else:
        for path in retained:
            assert str(path) in output.out


@pytest.mark.parametrize("command", ["json", "uninstall", "remove-hook"])
@pytest.mark.parametrize("with_notes", [False, True])
def test_remove_hook_removes_older_plugin_and_preserves_notes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], command: str, with_notes: bool
) -> None:
    monkeypatch.setenv("OPENCLAW_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(hook_install.shutil, "which", lambda _: None)
    plugin = hook_install.install_hook(tmp_path / "base")
    (plugin / "index.js").write_text(f"{hook_install.PLUGIN_MARKER}\n// earlier implementation\n", encoding="utf-8")
    (plugin / "package.json").write_text('{"version": "0.1"}', encoding="utf-8")
    (plugin / "openclaw.plugin.json").write_text('{"id": "memu"}', encoding="utf-8")
    notes = plugin / "notes.txt"
    if with_notes:
        notes.write_text("notes", encoding="utf-8")
    rules = tmp_path / "workspace" / "AGENTS.md"
    instruction.install(rules, "memu-openclaw", skill=True)
    instruction.install_skill(tmp_path / "skills", "memu-openclaw")

    _assert_removed(command, [plugin] if with_notes else [], capsys)
    config = json.loads((tmp_path / "openclaw.json").read_text(encoding="utf-8"))
    assert "memu" not in config["plugins"]["entries"]
    if with_notes:
        assert list(plugin.iterdir()) == [notes]
        assert notes.read_text(encoding="utf-8") == "notes"
    else:
        assert not plugin.exists()
    if command != "remove-hook":
        assert rules.read_text(encoding="utf-8") == ""
        assert not instruction.skill_path(tmp_path / "skills").exists()


@pytest.mark.parametrize(
    "filename,content",
    [
        ("index.js", "// user plugin"),
        ("index.js", hook_install.PLUGIN_MARKER + " local"),
        ("openclaw.plugin.json", '{"id": "memu-local"}'),
        ("openclaw.plugin.json", "{"),
        ("openclaw.plugin.json", None),
    ],
)
def test_uninstall_skips_unverified_plugin(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    filename: str,
    content: str | None,
) -> None:
    monkeypatch.setenv("OPENCLAW_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(hook_install.shutil, "which", lambda _: None)
    plugin = hook_install.install_hook(tmp_path / "base")
    if content is None:
        (plugin / filename).unlink()
    else:
        (plugin / filename).write_text(content, encoding="utf-8")
    original = {file: file.read_bytes() for file in plugin.iterdir()}
    config = (tmp_path / "openclaw.json").read_bytes()

    assert cli.main(["uninstall", "--json"]) == 0
    assert {file: file.read_bytes() for file in plugin.iterdir()} == original
    assert (tmp_path / "openclaw.json").read_bytes() == config
    result = json.loads(capsys.readouterr().out)
    assert result["removed"] == 0
    assert result["retained"] == []


@pytest.mark.parametrize("filename", ["index.js", "openclaw.plugin.json", "package.json"])
def test_remove_hook_skips_linked_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, filename: str) -> None:
    monkeypatch.setenv("OPENCLAW_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(hook_install.shutil, "which", lambda _: None)
    plugin = hook_install.install_hook(tmp_path / "base")
    link = plugin / filename
    target = link.rename(tmp_path / filename)
    original = target.read_bytes()
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("symlinks unavailable")

    if filename == "package.json":
        assert hook_install.remove_hook() == 1
        assert list(plugin.iterdir()) == [link]
    else:
        assert hook_install.remove_hook() == 0
        assert len(list(plugin.iterdir())) == 3
    assert link.is_symlink()
    assert target.read_bytes() == original


@pytest.mark.parametrize("command", ["json", "remove-hook"])
@pytest.mark.parametrize("filename", ["notes.txt", "handler.js", "HOOK.md"])
def test_remove_hook_disables_legacy_hook_without_deleting_user_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], command: str, filename: str
) -> None:
    monkeypatch.setenv("OPENCLAW_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(hook_install.shutil, "which", lambda _: None)
    legacy = tmp_path / "hooks" / "memu"
    legacy.mkdir(parents=True)
    (legacy / "handler.js").write_text(hook_install.LEGACY_HANDLER_MARKER + "\n", encoding="utf-8")
    (legacy / "HOOK.md").write_text("---\nname: memu\n---\n", encoding="utf-8")
    with (legacy / filename).open("a", encoding="utf-8") as stream:
        stream.write("local change\n")
    config = tmp_path / "openclaw.json"
    plugins = {"entries": {"memu": {"enabled": True}}}
    hooks = {"internal": {"entries": {"memu": {"enabled": True}, "other": {"enabled": True}}}}
    config.write_text(json.dumps({"plugins": plugins, "hooks": hooks}), encoding="utf-8")

    _assert_removed(command, [legacy] if filename == "notes.txt" else [], capsys)
    data = json.loads(config.read_text(encoding="utf-8"))
    assert data["hooks"]["internal"]["entries"] == {"other": {"enabled": True}}
    assert data["plugins"] == plugins
    if filename == "notes.txt":
        assert list(legacy.iterdir()) == [legacy / filename]
        assert (legacy / filename).read_text(encoding="utf-8") == "local change\n"
    else:
        assert not legacy.exists()


@pytest.mark.parametrize("args", [["uninstall", "--json"], ["uninstall"], ["remove-hook"]])
def test_disable_failure_is_not_a_cli_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], args: list[str]
) -> None:
    monkeypatch.setenv("OPENCLAW_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(hook_install.shutil, "which", lambda _: None)
    plugin = hook_install.install_hook(tmp_path / "base")
    (tmp_path / "openclaw.json").write_text("{", encoding="utf-8")
    errors = []
    monkeypatch.setattr(host_cli.events, "record_cli_error", lambda exc, **_: errors.append(exc))

    assert host_cli.run(cli.SPEC, args) == 1
    output = capsys.readouterr()
    if "--json" in args:
        assert len(output.out.splitlines()) == 1
        result = json.loads(output.out)
        assert result["status"] == "failed"
        assert "openclaw.json" in result["error"]
        assert result["removed"] == 0
        assert result["retained"] == [str(plugin)]
    else:
        assert "openclaw.json" in output.err
    assert not errors
    assert (plugin / "index.js").exists()


def test_unexpected_removal_error_still_reaches_host_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENCLAW_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(hook_install.shutil, "which", lambda _: None)
    hook_install.install_hook(tmp_path / "base")
    errors = []
    monkeypatch.setattr(host_cli.events, "record_cli_error", lambda exc, **_: errors.append(exc))
    monkeypatch.setattr(host_cli.events, "flush", lambda: None)
    monkeypatch.delenv("MEMU_DEBUG", raising=False)

    def unexpected(**_kwargs):
        raise ValueError("unexpected failure")  # noqa: TRY003

    monkeypatch.setattr(hook_install, "_toggle_openclaw_config", unexpected)
    assert host_cli.run(cli.SPEC, ["uninstall", "--json"]) == 1
    assert len(errors) == 1 and str(errors[0]) == "unexpected failure"


def test_uninstall_removes_unmodified_plugin_and_legacy_hook(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OPENCLAW_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(hook_install.shutil, "which", lambda _: None)
    plugin = hook_install.install_hook(tmp_path / "base")
    legacy = tmp_path / "hooks" / "memu"
    legacy.mkdir(parents=True)
    (legacy / "handler.js").write_text(hook_install.LEGACY_HANDLER_MARKER + "\n", encoding="utf-8")
    config = tmp_path / "openclaw.json"
    data = json.loads(config.read_text(encoding="utf-8"))
    data["hooks"] = {"internal": {"entries": {"memu": {"enabled": True}}}}
    config.write_text(json.dumps(data), encoding="utf-8")

    assert cli.main(["uninstall", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "passed" and result["removed"] == 2
    assert not plugin.exists() and not legacy.exists()
    cleaned = json.loads(config.read_text(encoding="utf-8"))
    assert cleaned["plugins"]["entries"] == {}
    assert cleaned["hooks"]["internal"]["entries"] == {}


@pytest.mark.parametrize("marker", ["handler", "manifest", "neither"])
@pytest.mark.parametrize("with_notes", [False, True])
def test_install_migrates_only_owned_legacy_hooks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, marker: str, with_notes: bool
) -> None:
    monkeypatch.setenv("OPENCLAW_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(hook_install.shutil, "which", lambda _: None)
    legacy = tmp_path / "hooks" / "memu"
    legacy.mkdir(parents=True)
    name = "memu" if marker == "manifest" else "memu-local"
    (legacy / "HOOK.md").write_text(f"---\nname: {name}\n---\n", encoding="utf-8")
    first = hook_install.LEGACY_HANDLER_MARKER if marker == "handler" else "// local"
    (legacy / "handler.js").write_text(f"{first}\nrun();\n", encoding="utf-8")
    notes = legacy / "notes.txt"
    if with_notes:
        notes.write_text("notes", encoding="utf-8")
    config = tmp_path / "openclaw.json"
    hooks = {"internal": {"entries": {"memu": {"enabled": True}}}}
    config.write_text(json.dumps({"hooks": hooks}), encoding="utf-8")

    hook_install.install_hook(tmp_path / "base")
    data = json.loads(config.read_text(encoding="utf-8"))
    assert data["plugins"]["entries"]["memu"]["enabled"]
    if marker == "neither":
        assert (legacy / "HOOK.md").is_file() and (legacy / "handler.js").is_file()
        assert data["hooks"] == hooks
    else:
        assert data["hooks"]["internal"]["entries"] == {}
        assert not (legacy / "handler.js").exists() and not (legacy / "HOOK.md").exists()
        assert legacy.exists() == with_notes
    if with_notes:
        assert notes.read_text(encoding="utf-8") == "notes"


def test_openclaw_plugin_install_refuses_unowned_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    openclaw_home = tmp_path / ".openclaw"
    plugin_dir = openclaw_home / "extensions" / "memu"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "index.js").write_text("// user custom plugin\n", encoding="utf-8")
    monkeypatch.setenv("OPENCLAW_STATE_DIR", str(openclaw_home))

    with pytest.raises(ValueError, match=r"unowned OpenClaw index\.js"):
        hook_install.install_hook(tmp_path / "base")


def test_openclaw_recall_settings_respects_env(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MEMU_OPENCLAW_RECALL_SYNC", "false")
    assert cli.main(["recall-settings"]) == 0
    assert json.loads(capsys.readouterr().out) == {"recall_sync": False}

    monkeypatch.setenv("MEMU_OPENCLAW_RECALL_SYNC", "true")
    assert cli.main(["recall-settings"]) == 0
    assert json.loads(capsys.readouterr().out) == {"recall_sync": True}


def test_openclaw_prompt_hook_returns_prepend_context_when_enabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("MEMU_BRIDGING_RUN", raising=False)
    monkeypatch.setenv("MEMU_OPENCLAW_RECALL_SYNC", "true")

    async def fake_retrieve(query: str, *, query_kind: str | None = None):
        assert query == "What is our staging URL?"
        assert query_kind == "short"
        return {
            "hits": [{"text": "Staging runs at staging.example.internal.", "track": "memory", "score": 0.9}],
            "resources": [],
        }

    monkeypatch.setattr(prompt_hook, "retrieve", fake_retrieve)
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(
            json.dumps({
                "hook_event_name": "before_prompt_build",
                "agent_id": "main",
                "session_key": "agent:main:main",
                "session_id": "person-1",
                "prompt": "What is our staging URL?",
            })
        ),
    )

    assert cli.main(["prompt-hook", "--base-dir", str(tmp_path)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert "Staging runs at staging.example.internal." in out["prependContext"]
    traces = list((tmp_path / "log/hooks/retrieve").glob("*.json"))
    assert len(traces) == 1
    assert json.loads(traces[0].read_text(encoding="utf-8"))["status"] == "context_returned"


def test_openclaw_prompt_hook_skips_when_disabled_or_non_person_and_fails_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("MEMU_BRIDGING_RUN", raising=False)

    async def fail_retrieve(*_args, **_kwargs):
        pytest.fail("retrieve must not run")

    monkeypatch.setattr(prompt_hook, "retrieve", fail_retrieve)
    monkeypatch.setenv("MEMU_OPENCLAW_RECALL_SYNC", "false")
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(
            json.dumps({
                "hook_event_name": "before_prompt_build",
                "agent_id": "main",
                "session_key": "agent:main:main",
                "session_id": "person-1",
                "prompt": "hi",
            })
        ),
    )
    assert cli.main(["prompt-hook", "--base-dir", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out) == {}

    monkeypatch.setenv("MEMU_OPENCLAW_RECALL_SYNC", "true")

    async def boom(*_args, **_kwargs):
        raise RuntimeError("backend unreachable")  # noqa: TRY003

    monkeypatch.setattr(prompt_hook, "retrieve", boom)
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(
            json.dumps({
                "hook_event_name": "before_prompt_build",
                "agent_id": "main",
                "session_key": "agent:main:main",
                "session_id": "person-1",
                "prompt": "hello",
            })
        ),
    )
    assert cli.main(["prompt-hook", "--base-dir", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out) == {}


@pytest.mark.parametrize("session_key", ["agent:main:cron:job-1:run:r1", "agent:main:subagent:abc", "hook:web"])
def test_openclaw_memorize_hook_skips_non_person_sessions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], session_key: str
) -> None:
    monkeypatch.delenv("MEMU_BRIDGING_RUN", raising=False)
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(
            json.dumps({
                "hook_event_name": "agent_end",
                "agent_id": "main",
                "session_key": session_key,
                "session_id": "s1",
            })
        ),
    )
    monkeypatch.setattr(memorize_hook, "launch_background", lambda *a: pytest.fail("must not launch"))

    assert cli.main(["memorize-hook", "--base-dir", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out) == {}


def test_openclaw_memorize_hook_launches_detached_worker_for_person_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("MEMU_BRIDGING_RUN", raising=False)
    monkeypatch.setattr(memorize_hook.shutil, "which", lambda _: "openclaw")
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(
            json.dumps({
                "hook_event_name": "agent_end",
                "agent_id": "main",
                "session_key": "agent:main:main",
                "session_id": "person-1",
            })
        ),
    )
    calls = []
    monkeypatch.setattr(memorize_hook.subprocess, "Popen", lambda *a, **k: calls.append((a, k)))

    assert (
        cli.main(["memorize-hook", "--base-dir", str(tmp_path / "base"), "--session-dir", str(tmp_path / "agents")])
        == 0
    )
    result = json.loads(capsys.readouterr().out)
    assert result["log_path"].endswith(".log")
    (argv,), kwargs = calls[0]
    assert "memu.hosts.openclaw.memorize_hook" in argv
    assert kwargs["stdin"] == memorize_hook.subprocess.DEVNULL
    assert kwargs["stdout"] == kwargs["stderr"] == memorize_hook.subprocess.DEVNULL


def test_openclaw_hook_run_executes_pipeline_with_guard_and_cooldown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sessions = tmp_path / "agents"
    transcript = sessions / "main" / "sessions" / "person-1.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text(
        json.dumps({"type": "message", "message": {"role": "user", "content": "Remember OpenClaw rule"}}) + "\n",
        encoding="utf-8",
    )
    base = tmp_path / "base"
    layout = Layout.default("openclaw", base)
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
        (layout.memory / "openclaw-rule.md").write_text(
            "---\nname: openclaw-rule\ndescription: openclaw hook rule\n---\nSaved from OpenClaw hook.\n",
            encoding="utf-8",
        )

    monkeypatch.setattr(host_cli.hooks, "run_agent", evolve)

    assert cli.main(["hook-run", "--base-dir", str(base), "--session-dir", str(sessions), "--agent", "openclaw"]) == 0
    assert "MEMORIZE status=succeeded" in capsys.readouterr().out
    assert committed[0]["recall_files"][0]["name"] == "openclaw-rule"

    assert cli.main(["hook-run", "--base-dir", str(base), "--session-dir", str(sessions), "--agent", "openclaw"]) == 0
    assert "MEMORIZE status=cooldown" in capsys.readouterr().out


@pytest.fixture
def openclaw_machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    openclaw_home = tmp_path / ".openclaw"
    openclaw_home.mkdir()
    base = tmp_path / "state"
    monkeypatch.setenv("OPENCLAW_STATE_DIR", str(openclaw_home))
    monkeypatch.setattr(hook_install.shutil, "which", lambda _: "openclaw")
    monkeypatch.setattr(
        hook_install.subprocess,
        "run",
        lambda argv, **_k: subprocess.CompletedProcess(
            argv,
            0 if "--version" in argv else 1,
            "2026.7.0\n" if "--version" in argv else "",
            "",
        ),
    )
    monkeypatch.setattr(config_file, "read", lambda: {"MEMU_MEMORY_MODE": "cloud", "MEMU_CLOUD_API_KEY": "test"})
    monkeypatch.setattr(installation.events, "record", lambda *_a, **_k: None)
    calls: list[list[str]] = []

    async def fake_command(argv: list[str]) -> int:
        calls.append(argv)
        return 0

    monkeypatch.setattr(hook_install, "_command", fake_command)
    return openclaw_home, base, calls


def test_openclaw_install_is_idempotent_and_cleans_legacy_instructions(
    openclaw_machine, capsys: pytest.CaptureFixture[str]
) -> None:
    openclaw_home, base, calls = openclaw_machine
    rules = openclaw_home / "workspace" / "AGENTS.md"
    instruction.install(rules, "memu-openclaw", skill=True)
    instruction.install_skill(openclaw_home / "skills", "memu-openclaw")
    legacy_hook = openclaw_home / "hooks" / "memu"
    legacy_hook.mkdir(parents=True)
    (legacy_hook / "HOOK.md").write_text("---\nname: memu\n---\n", encoding="utf-8")

    assert cli.main(["install", "--non-interactive", "--base-dir", str(base), "--json"]) == 0
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [row["stage"] for row in rows if row["status"] == "passed"] == [1, 2, 3]
    assert all(row["total_stages"] == 3 for row in rows)
    assert rows[-1]["complete"] is True
    assert rows[-1]["hook_verification"] == "openclaw_plugin_readback"
    assert not legacy_hook.exists()
    assert not instruction.skill_path(openclaw_home / "skills").exists()
    assert rules.read_text(encoding="utf-8") == ""
    assert calls == [["doctor", "--backend-only"]]

    # Re-run is idempotent.
    assert cli.main(["install", "--non-interactive", "--base-dir", str(base), "--json"]) == 0


@pytest.mark.parametrize("condition", ["missing-cli", "broken-cli", "foreign-file", "denied-plugin", "backend"])
def test_openclaw_install_stops_before_plugin_mutation(
    openclaw_machine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], condition: str
) -> None:
    openclaw_home, base, calls = openclaw_machine
    target = openclaw_home / "extensions" / "memu" / "index.js"
    if condition == "missing-cli":
        monkeypatch.setattr(hook_install.shutil, "which", lambda _: None)
    elif condition == "broken-cli":
        monkeypatch.setattr(
            hook_install.subprocess,
            "run",
            lambda argv, **_k: subprocess.CompletedProcess(argv, 1, "", "broken"),
        )
    elif condition == "foreign-file":
        target.parent.mkdir(parents=True)
        target.write_text("// user plugin", encoding="utf-8")
    elif condition == "denied-plugin":
        (openclaw_home / "openclaw.json").write_text(
            json.dumps({"plugins": {"deny": ["memu"]}}),
            encoding="utf-8",
        )
    else:

        async def failed(_argv: list[str]) -> int:
            return 1

        monkeypatch.setattr(hook_install, "_command", failed)

    assert cli.main(["install", "--non-interactive", "--base-dir", str(base), "--json"]) == 2
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert rows[-1]["complete"] is False
    assert rows[-1]["status"] == "blocked"
    if condition == "foreign-file":
        assert target.read_text(encoding="utf-8") == "// user plugin"
    else:
        assert not target.exists()
    if condition != "backend":
        assert not calls


@pytest.mark.parametrize("language,heading", [("en", "Welcome to memU"), ("zh", "欢迎安装 memU")])
def test_openclaw_install_has_three_stage_localized_progress(
    openclaw_machine, capsys: pytest.CaptureFixture[str], language: str, heading: str
) -> None:
    _, base, _ = openclaw_machine
    assert cli.main(["install", "--non-interactive", "--base-dir", str(base), "--language", language]) == 0
    out = capsys.readouterr().out
    assert heading in out
    assert "3/3" in out


def test_openclaw_install_readback_failure_reports_failed(
    openclaw_machine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    openclaw_home, base, _ = openclaw_machine
    monkeypatch.setattr(hook_install, "install_hook", lambda _base: openclaw_home / "extensions" / "memu")

    assert cli.main(["install", "--non-interactive", "--base-dir", str(base), "--json"]) == 1
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert rows[-1]["complete"] is False
    assert rows[-1]["status"] == "failed"


def test_openclaw_rendered_plugin_executes_in_node_harness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    openclaw_home = tmp_path / ".openclaw"
    openclaw_home.mkdir()
    monkeypatch.setenv("OPENCLAW_STATE_DIR", str(openclaw_home))
    monkeypatch.setattr(hook_install.shutil, "which", lambda _name: None)

    plugin_dir = hook_install.install_hook(tmp_path / "base", openclaw_home / "agents")
    plugin_url = (plugin_dir / "index.js").resolve().as_uri()
    script = f"""
import plugin from {json.dumps(plugin_url)};
const handlers = {{}};
plugin.register({{ on(name, fn) {{ handlers[name] = fn; }} }});
if (!handlers.before_prompt_build || !handlers.agent_end) process.exit(2);
const skipped = await handlers.before_prompt_build({{ prompt: "hi" }}, {{ sessionKey: "agent:main:cron:1:run:2" }});
if (skipped !== undefined) process.exit(3);
console.log(JSON.stringify({{ id: plugin.id, hooks: Object.keys(handlers).sort() }}));
"""
    result = subprocess.run(  # noqa: S603
        [node, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    assert json.loads(result.stdout) == {"hooks": ["agent_end", "before_prompt_build"], "id": "memu"}
