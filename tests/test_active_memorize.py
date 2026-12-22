"""Active memorization: the on-demand guide and the opt-in skill that points to it."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from memu import cli
from memu.app.memorize.input import MemorizeInput, ToolCallInput, ToolResultInput
from memu.hosts import instruction
from memu.hosts.claude_code.cli import main as claude_main
from memu.hosts.codex.cli import main as codex_main
from memu.hosts.cursor.cli import main as cursor_main
from memu.hosts.openclaw.cli import main as openclaw_main
from memu.hosts.pi.cli import main as pi_main

HOSTS = [
    ("memu-claude-code", claude_main, ".claude/skills"),
    ("memu-codex", codex_main, ".codex/skills"),
    ("memu-pi", pi_main, ".pi/agent/skills"),
    ("memu-openclaw", openclaw_main, ".openclaw/skills"),
]


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    for name in (*cli.BACKGROUND_RUN_ENVS, "PI_CODING_AGENT_DIR", "OPENCLAW_STATE_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("memu.events.flush", lambda: None)
    return tmp_path


@pytest.fixture(params=HOSTS, ids=[host[0] for host in HOSTS])
def host(request: pytest.FixtureRequest, home: Path) -> Any:
    binary, main, skills = request.param
    return binary, main, home / skills / instruction.MEMORIZE_SKILL_NAME / "SKILL.md"


def test_guide_examples_match_the_input_contract(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "_build_backend", lambda _args: pytest.fail("the guide must not open a backend"))
    assert cli.main(["memorize", "instructions"]) == 0
    guide = capsys.readouterr().out
    payload, call, result = [json.loads(text) for text in re.findall(r"```json\n(.*?)\n```", guide, re.S)]
    MemorizeInput.model_validate(payload)
    ToolCallInput.model_validate(call)
    ToolResultInput.model_validate(result)
    # Every command the guide tells an agent to run must parse.
    commands = re.findall(r"^memu (memorize .*)$", guide, re.M)
    assert [command.split()[1] for command in commands] == ["prepare", "commit", "discard"]
    for command in commands:
        cli.build_parser().parse_args(command.replace("<run-id>", "run-test").split())
    assert not (home / ".memu/developer").exists()


@pytest.mark.parametrize("marker", cli.BACKGROUND_RUN_ENVS)
def test_background_worker_gets_no_guide_to_follow(
    marker: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(marker, "1")
    assert cli.main(["memorize", "instructions"]) == 0
    output = capsys.readouterr().out
    assert "background run" in output
    assert "memorize prepare" not in output


def test_skill_install_upgrade_and_removal(host: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _, main, skill = host
    assert main(["install-memorize-skill", "--dry-run"]) == 0
    assert not skill.exists()

    with monkeypatch.context() as earlier:
        earlier.setattr(instruction, "MEMORIZE_SKILL", "previous release\n")
        assert main(["install-memorize-skill"]) == 0
    assert skill.read_text(encoding="utf-8") == "previous release\n"
    assert main(["install-memorize-skill"]) == 0
    assert skill.read_text(encoding="utf-8") == instruction.MEMORIZE_SKILL
    assert "memu memorize instructions" in instruction.MEMORIZE_SKILL

    assert main(["remove-memorize-skill"]) == 0
    assert not skill.parent.exists()
    assert main(["remove-memorize-skill"]) == 0


def test_a_skill_the_user_wrote_is_never_touched(host: Any) -> None:
    _, main, skill = host
    skill.parent.mkdir(parents=True)
    skill.write_text("my own memu-memorize skill\n", encoding="utf-8")
    assert main(["install-memorize-skill"]) != 0
    assert main(["remove-memorize-skill"]) == 0
    assert main(["uninstall"]) == 0
    assert skill.read_text(encoding="utf-8") == "my own memu-memorize skill\n"


def test_edits_to_the_installed_skill_are_preserved(host: Any) -> None:
    _, main, skill = host
    assert main(["install-memorize-skill"]) == 0
    skill.write_text("edited\n", encoding="utf-8")
    for command in ("install-memorize-skill", "remove-memorize-skill", "uninstall"):
        assert main([command]) != 0
        assert skill.read_text(encoding="utf-8") == "edited\n"


def test_host_uninstall_removes_the_installed_skill(host: Any) -> None:
    _, main, skill = host
    assert main(["install-memorize-skill"]) == 0
    assert main(["uninstall"]) == 0
    assert not skill.parent.exists()


def test_legacy_retrieval_cleanup_keeps_the_opt_in_skill(host: Any) -> None:
    """Hook installers run this cleanup, so reinstalling a host must not undo the opt-in."""
    binary, main, skill = host
    assert main(["install-memorize-skill"]) == 0
    instruction.cleanup([], binary, skills_dir=skill.parents[1])
    assert skill.is_file()


@pytest.mark.parametrize(
    ("main", "variable"), [(pi_main, "PI_CODING_AGENT_DIR"), (openclaw_main, "OPENCLAW_STATE_DIR")]
)
def test_relocated_host_home_is_respected(
    main: Any, variable: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(variable, str(tmp_path / "relocated"))
    skill = tmp_path / "relocated/skills" / instruction.MEMORIZE_SKILL_NAME / "SKILL.md"
    assert main(["install-memorize-skill"]) == 0
    assert skill.is_file()
    assert main(["uninstall"]) == 0
    assert not skill.parent.exists()


def test_hosts_without_skills_do_not_offer_the_command() -> None:
    with pytest.raises(SystemExit):
        cursor_main(["install-memorize-skill"])
