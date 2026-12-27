"""Legacy Windows Task Scheduler cleanup & hook-only schedule retirement."""

from __future__ import annotations

import dataclasses
import subprocess
import sys
from importlib.resources import files
from pathlib import Path

import pytest

from memu.hosts.bridging import Layout
from memu.hosts.claude_code.cli import SPEC as CLAUDE
from memu.hosts.codex.cli import SPEC as CODEX
from memu.hosts.cursor.cli import SPEC as CURSOR
from memu.hosts.hermes.cli import SPEC as HERMES
from memu.hosts.host_cli import HostSpec, build_parser, run
from memu.hosts.openclaw.cli import SPEC as OPENCLAW
from memu.hosts.pi.cli import SPEC as PI
from memu.hosts.scheduling import windows
from memu.hosts.workbuddy.cli import SPEC as WORKBUDDY

SPECS = (CLAUDE, CURSOR, HERMES, CODEX, OPENCLAW, WORKBUDDY, PI)

EXPECTED_TASK_NAMES = {
    "claude-code": ("memu-bridging-claude-code", ("memu-remember-claude-code",)),
    "cursor": ("memu-bridging-cursor", ()),
    "hermes": ("memu-bridging-hermes", ()),
    "codex": ("memu-bridging-codex", ("memu-remember", "memu-bridging")),
    "openclaw": ("memu-bridging-openclaw", ("memu-remember", "memu-bridging")),
    "workbuddy": ("memu-bridging-workbuddy", ()),
    "pi": ("memu-bridging-pi", ()),
}


def test_task_names_are_declared_once_per_host() -> None:
    assert {spec.host: (spec.task_name, spec.former_task_names) for spec in SPECS} == EXPECTED_TASK_NAMES
    for spec in SPECS:
        assert spec.all_task_names == (spec.task_name, *spec.former_task_names)
        assert spec.task_doc_name == f"create-{spec.task_name}-task"
        assert len(set(spec.all_task_names)) == len(spec.all_task_names)


def test_host_spec_rejects_invalid_task_names() -> None:
    with pytest.raises(ValueError, match="invalid task_name"):
        dataclasses.replace(CLAUDE, task_name="memu remember claude")
    with pytest.raises(ValueError, match="must not also appear"):
        dataclasses.replace(CLAUDE, former_task_names=(CLAUDE.task_name,))
    with pytest.raises(ValueError, match="duplicates"):
        dataclasses.replace(CLAUDE, former_task_names=("old", "old"))


def test_claude_task_guide_uses_host_spec_tokens() -> None:
    task_source = (files("memu.hosts.claude_code") / "BRIDGING_TASK.md").read_text(encoding="utf-8")
    install_source = (files("memu.hosts.claude_code") / "INSTALL.md").read_text(encoding="utf-8")
    task_doc = CLAUDE.render_doc(task_source)
    install_doc = CLAUDE.render_doc(install_source)

    assert task_doc == ""
    assert CLAUDE.task_name in install_doc
    assert all(name in install_doc for name in CLAUDE.former_task_names)
    assert windows.TASK_PATH not in task_doc and windows.TASK_PATH not in install_doc
    assert "{{" not in task_doc and "{{" not in install_doc


def test_legacy_task_script_is_limited_to_the_given_task() -> None:
    script = windows.unregister_if_present_script("memu-remember-claude-code")
    assert "memu-remember-claude-code" in script
    assert "memu-bridging-claude-code" not in script
    assert windows.TASK_PATH in script
    assert "Get-ScheduledTask" in script
    assert "Unregister-ScheduledTask" in script


def test_claude_uninstall_removes_only_known_identities(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    scripts: list[str] = []
    monkeypatch.setattr(windows.platform, "system", lambda: "Windows")

    def execute(script: str) -> subprocess.CompletedProcess[str]:
        scripts.append(script)
        return subprocess.CompletedProcess([], 0, "", "")

    monkeypatch.setattr(windows, "_run_powershell", execute)

    assert windows.uninstall(CLAUDE, Layout.default(host=CLAUDE.host, base=tmp_path)) == 0
    assert len(scripts) == 2
    assert "memu-remember-claude-code" in scripts[0]
    assert "memu-bridging-claude-code" in scripts[1]


def test_windows_uninstall_checks_every_former_name(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    spec = dataclasses.replace(CLAUDE, former_task_names=("memu-old-one", "memu-old-two"))
    scripts: list[str] = []
    monkeypatch.setattr(windows.platform, "system", lambda: "Windows")

    def execute(script: str) -> subprocess.CompletedProcess[str]:
        scripts.append(script)
        return subprocess.CompletedProcess([], 0, "", "")

    monkeypatch.setattr(windows, "_run_powershell", execute)

    assert windows.uninstall(spec, Layout.default(host=spec.host, base=tmp_path)) == 0
    assert len(scripts) == len(spec.all_task_names)
    assert all(any(name in script for script in scripts) for name in spec.all_task_names)


def test_cursor_headless_hook_carries_the_trust_flag() -> None:
    assert CURSOR.hook is not None
    assert CURSOR.hook.agent.argv == ("cursor-agent", "--trust", "--output-format", "stream-json", "-p")


def test_all_hosts_use_hook_or_native_backends() -> None:
    assert {spec.host: spec.schedule_backend for spec in SPECS} == {
        "claude-code": "hook",
        "cursor": "hook",
        "hermes": "hook",
        "codex": "native",
        "openclaw": "hook",
        "pi": "hook",
        "workbuddy": "hook",
    }


def test_execution_entry_points_are_windows_only(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(windows.platform, "system", lambda: "Linux")
    layout = Layout.default(host=CLAUDE.host, base=tmp_path)
    for call in (
        lambda: windows.uninstall(CLAUDE, layout),
        lambda: windows.cleanup(HERMES, layout, remove=False),
    ):
        with pytest.raises(RuntimeError):
            call()


def test_cleanup_script_escapes_single_quotes_in_paths() -> None:
    # A username with an apostrophe (C:\Users\O'Brien) must not break PowerShell single quotes.
    assert "O''Brien" in windows.cleanup_script(HERMES, Layout.default(HERMES.host, Path("C:\\O'Brien")), remove=False)


def test_powershell_runs_with_a_utf8_console(monkeypatch: pytest.MonkeyPatch) -> None:
    # Windows PowerShell writes redirected output in the console code page; without
    # the switch a localized error message is decoded as UTF-8 and becomes unreadable.
    argvs: list[list[str]] = []

    def execute(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        argvs.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(windows.subprocess, "run", execute)

    windows._run_powershell("Write-Output ok")

    command = argvs[0][-1]
    assert command.startswith("try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}; ")
    assert command.endswith("Write-Output ok")


@pytest.mark.skipif(sys.platform != "win32", reason="runs the real Windows PowerShell")
def test_powershell_output_outside_the_console_code_page_stays_readable() -> None:
    # The cleanup scripts report failures through [Console]::Error.WriteLine.
    message = "任务计划程序服务不可用。"
    proc = windows._run_powershell(f"[Console]::Error.WriteLine('{message}')")

    assert proc.returncode == 0
    assert proc.stderr.strip() == message


def test_all_bridging_task_docs_are_disabled() -> None:
    for spec in SPECS:
        assert (files(spec.package) / "BRIDGING_TASK.md").read_text(encoding="utf-8") == ""


def test_hermes_guides_point_to_hooks_and_legacy_cleanup() -> None:
    hermes_install = (files("memu.hosts.hermes") / "INSTALL.md").read_text(encoding="utf-8")
    hermes_uninstall = (files("memu.hosts.hermes") / "UNINSTALL.md").read_text(encoding="utf-8")
    assert "memu-hermes install" in hermes_install
    assert "memu-hermes docs task" not in hermes_install
    assert "memu-hermes schedule uninstall" in hermes_install
    assert "memu-hermes uninstall" in hermes_uninstall


def test_workbuddy_guides_point_to_hooks() -> None:
    workbuddy_install = (files("memu.hosts.workbuddy") / "INSTALL.md").read_text(encoding="utf-8")
    workbuddy_uninstall = (files("memu.hosts.workbuddy") / "UNINSTALL.md").read_text(encoding="utf-8")
    assert "memu-workbuddy install" in workbuddy_install
    assert "settings.json" in workbuddy_install
    assert "memu-workbuddy uninstall" in workbuddy_uninstall
    assert "automation_update" not in workbuddy_install
    assert "automation_update" not in workbuddy_uninstall


def test_cursor_guides_point_to_hooks() -> None:
    cursor_install = (files("memu.hosts.cursor") / "INSTALL.md").read_text(encoding="utf-8")
    cursor_uninstall = (files("memu.hosts.cursor") / "UNINSTALL.md").read_text(encoding="utf-8")
    assert "memu-cursor install" in cursor_install
    assert "hooks.json" in cursor_install
    assert "memu-cursor uninstall" in cursor_uninstall


def test_openclaw_guides_point_to_hooks() -> None:
    openclaw_install = (files("memu.hosts.openclaw") / "INSTALL.md").read_text(encoding="utf-8")
    openclaw_uninstall = (files("memu.hosts.openclaw") / "UNINSTALL.md").read_text(encoding="utf-8")
    assert "memu-openclaw install" in openclaw_install
    assert "extensions/memu" in openclaw_install
    assert "memu-openclaw uninstall" in openclaw_uninstall
    assert ".cron_job.openclaw.json" not in openclaw_install
    assert ".cron_job.openclaw.json" not in openclaw_uninstall


def test_claude_preflight_never_treats_task_presence_as_current() -> None:
    doc = (files("memu.hosts.claude_code") / "INSTALL.md").read_text(encoding="utf-8")
    assert "memu-claude-code install --non-interactive" in doc
    assert "memu-claude-code schedule install" not in doc
    assert "memu-claude-code docs task" not in doc


@pytest.mark.parametrize("spec", SPECS, ids=lambda spec: spec.host)
@pytest.mark.parametrize("system", ("Windows", "Linux", "Darwin"))
@pytest.mark.parametrize("action", ("install", "verify", "status", "uninstall"))
def test_hook_host_schedule_actions_on_every_platform(
    monkeypatch: pytest.MonkeyPatch, spec: HostSpec, system: str, action: str
) -> None:
    monkeypatch.setattr(windows.platform, "system", lambda: system)
    if spec is CLAUDE and (action == "uninstall" or (action == "status" and system == "Darwin")):
        args = build_parser(spec).parse_args(["schedule", action])
        assert args.action == action and callable(args.handler)
        return
    if spec is HERMES and action in {"status", "uninstall"}:
        args = build_parser(spec).parse_args(["schedule", action])
        assert args.action == action and callable(args.handler)
        return
    with pytest.raises(SystemExit) as exc:
        run(spec, ["schedule", action])
    assert exc.value.code == 2


@pytest.mark.parametrize("exit_code", (0, 1))
def test_claude_legacy_uninstall_delegates_to_shared_helper(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, exit_code: int
) -> None:
    from memu.hosts import scheduling

    monkeypatch.setattr(windows.platform, "system", lambda: "Windows")
    calls: list[Layout] = []

    def uninstall(spec: HostSpec, layout: Layout) -> int:
        assert spec is CLAUDE
        calls.append(layout)
        return exit_code

    monkeypatch.setattr(scheduling, "uninstall", uninstall)
    assert run(CLAUDE, ["schedule", "uninstall", "--base-dir", str(tmp_path)]) == exit_code
    assert len(calls) == 1 and calls[0].base == tmp_path


@pytest.mark.parametrize("system", ("Linux",))
def test_claude_legacy_uninstall_reports_unperformed_unix_cleanup(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], system: str
) -> None:
    from memu.hosts import scheduling

    monkeypatch.setattr(windows.platform, "system", lambda: system)

    def unexpected(spec: HostSpec, layout: Layout) -> int:
        pytest.fail("Unix cleanup must not invoke the Windows helper")

    monkeypatch.setattr(scheduling, "uninstall", unexpected)
    assert run(CLAUDE, ["schedule", "uninstall"]) == 1
    assert "No scheduled tasks were inspected or removed" in capsys.readouterr().err
