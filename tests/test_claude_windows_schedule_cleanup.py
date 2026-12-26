"""Exercise the Claude Code schedule CLI without accessing Task Scheduler."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from memu.hosts.bridging import Layout
from memu.hosts.claude_code.cli import SPEC, main
from memu.hosts.hermes.cli import SPEC as HERMES
from memu.hosts.host_cli import build_parser
from memu.hosts.scheduling import windows

CURRENT, FORMER = SPEC.all_task_names
ARTIFACTS = ("memu-bridge.ps1", "bridge-prompt.txt", ".schedule.claude-code.json")
requires_powershell = pytest.mark.skipif(shutil.which("powershell.exe") is None, reason="requires Windows PowerShell")


@pytest.fixture
def base(monkeypatch, tmp_path):
    monkeypatch.setattr(windows.platform, "system", lambda: "Windows")
    directory = tmp_path / "O'Brien 记忆"
    directory.mkdir()
    for name in (*ARTIFACTS, "bridge.log"):
        (directory / name).write_text("keep", encoding="utf-8")
    return directory


def _run(base, capsys, action, status, reason, code):
    assert main(["schedule", action, "--base-dir", str(base)]) == code
    captured = capsys.readouterr()
    assert len(captured.out.splitlines()) == 1
    result = json.loads(captured.out)
    assert set(result) == {"status", "reason", "matched", "removed", "registrations", "errors"}
    assert (result["status"], result["reason"]) == (status, reason), result
    assert bool(result["errors"]) == (status == "failed")
    assert captured.err == "".join(f"{error}\n" for error in result["errors"])
    for name in ARTIFACTS:
        if action == "uninstall" and code == 0:
            assert not (base / name).exists()
        else:
            assert (base / name).read_text(encoding="utf-8") == "keep"
    assert (base / "bridge.log").read_text(encoding="utf-8") == "keep"
    return result


def test_status_uses_default_base_and_only_queries_known_names(monkeypatch, tmp_path):
    monkeypatch.setattr(windows.platform, "system", lambda: "Windows")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    args = build_parser(SPEC).parse_args(["schedule", "status"])
    assert args.action == "status"
    layout = Layout.default(SPEC.host, args.base_dir)
    assert layout.base == tmp_path / ".memu" / "hosts" / "claude-code"
    script = windows.cleanup_script(SPEC, layout, remove=False)
    assert f"$names = @('{CURRENT}', '{FORMER}')" in script
    assert f"$taskPath = '{windows.TASK_PATH}'" in script
    assert "Get-ScheduledTask -TaskPath $taskPath -TaskName $name -ErrorAction Stop" in script
    assert str(layout.base / windows.WRAPPER_NAME) in script
    assert "Disable-ScheduledTask" not in script and "Unregister-ScheduledTask" not in script
    assert "SilentlyContinue" not in script
    assert not layout.base.exists()


@pytest.mark.parametrize("action", ["status", "uninstall"])
@pytest.mark.parametrize("output", [None, "", "broken", "{}", '{"verified_absent":true}', "denied"])
def test_cannot_inspect_is_not_absence(monkeypatch, base, capsys, action, output):
    def execute(script):
        if output is None:
            raise FileNotFoundError("powershell.exe")
        if output == "denied":
            return subprocess.CompletedProcess([], 1, "", "access denied")
        return subprocess.CompletedProcess([], 0, output, "")

    monkeypatch.setattr(windows, "_run_powershell", execute)
    result = _run(base, capsys, action, "failed", "inspect_failed", 2)
    assert result["registrations"] == result["matched"] == result["removed"] == []


def test_absent_and_repeat_uninstall(monkeypatch, base, capsys):
    def execute(script):
        report: dict[str, object] = {
            "registrations": [],
            "removed": [],
            "errors": [],
            "reason": None,
            "verified_absent": True,
        }
        return subprocess.CompletedProcess([], 0, json.dumps(report), "")

    monkeypatch.setattr(windows, "_run_powershell", execute)
    for action in ("status", "uninstall", "uninstall"):
        result = _run(base, capsys, action, "absent", None, 0)
        assert result["registrations"] == result["matched"] == result["removed"] == []


@requires_powershell
@pytest.mark.parametrize("remove", [False, True])
def test_powershell_parses_script_without_running_it(base, remove):
    script = windows.cleanup_script(SPEC, Layout.default(SPEC.host, base), remove=remove)
    assert "O''Brien" in script
    assert "Stop-ScheduledTask" not in script and "Stop-Process" not in script
    parse = (
        "$errors = $null\n"
        f"$null = [System.Management.Automation.Language.Parser]::ParseInput({windows._ps_quote(script)}, "
        "[ref]$null, [ref]$errors)\n"
        "if ($errors) { $errors; exit 1 }"
    )
    proc = windows._run_powershell(parse)
    assert proc.returncode == 0, proc.stdout + proc.stderr


# Shadow all three cmdlets and turn off module auto-loading. Each invocation
# starts with two fixtures. The trace on stderr is separate from the CLI report.
_SCHEDULER = r"""
Import-Module Microsoft.PowerShell.Utility
$PSModuleAutoLoadingPreference = 'None'
$script:items = @{}
foreach ($id in @($current, $former)) {
    $script:items[$id] = [pscustomobject]@{
        TaskPath = '\memU\'; TaskName = $id; State = 'Ready'
        Principal = [pscustomobject]@{ UserId = $env:USERNAME }
        Actions = @([pscustomobject]@{
            Execute = 'powershell.exe'; Arguments = $arguments; WorkingDirectory = $base
        })
    }
}
$script:items[$former].Actions[0].WorkingDirectory = $null
$script:reads = 0
function Get-ScheduledTask {
    [CmdletBinding()] param($TaskPath, $TaskName)
    if ($TaskPath -ne '\memU\' -or $TaskName -notin @($current, $former)) { throw 'query out of scope' }
    [Console]::Error.WriteLine("get $TaskName")
    $script:reads++
    if ($mode -eq 'inspect' -and $script:reads -eq 2) { throw 'inspection denied' }
    if ($mode -eq 'readback' -and $script:reads -gt 2) { throw 'readback denied' }
    if ($script:items.ContainsKey($TaskName)) {
        $script:items[$TaskName]
    } else {
        $PSCmdlet.ThrowTerminatingError([System.Management.Automation.ErrorRecord]::new(
            [Exception]::new('no matches'), 'CmdletizationQuery_NotFound', 'ObjectNotFound', $TaskName))
    }
}
function Disable-ScheduledTask {
    [CmdletBinding()] param($InputObject)
    [Console]::Error.WriteLine("disable $($InputObject.TaskName)")
    $InputObject
}
function Unregister-ScheduledTask {
    [CmdletBinding(SupportsShouldProcess=$true)] param($InputObject)
    [Console]::Error.WriteLine("remove $($InputObject.TaskName)")
    if ($mode -eq 'denied' -or ($mode -eq 'partial' -and $InputObject.TaskName -eq $former)) { throw 'removal denied' }
    if ($mode -ne 'remaining') { $script:items.Remove($InputObject.TaskName) }
}
"""


def _scheduler(monkeypatch, base, changes="", mode=""):
    arguments = f'-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{base / windows.WRAPPER_NAME}"'
    setup = "\n".join([
        f"$base = {windows._ps_quote(str(base))}",
        f"$arguments = {windows._ps_quote(arguments)}",
        f"$current = '{CURRENT}'; $former = '{FORMER}'; $mode = '{mode}'",
        _SCHEDULER,
        changes,
    ])
    calls = []
    run = windows._run_powershell

    def execute(script):
        proc = run(setup + "\n" + script)
        assert proc.returncode == 0, proc.stderr
        calls.extend(proc.stderr.splitlines())
        return proc

    monkeypatch.setattr(windows, "_run_powershell", execute)
    return calls


READS = [f"get {CURRENT}", f"get {FORMER}"]
REMOVALS = [f"remove {CURRENT}", f"remove {FORMER}"]


@requires_powershell
def test_both_names_and_working_directories_then_readback(monkeypatch, base, capsys):
    calls = _scheduler(monkeypatch, base, "$items[$former].State = 'Disabled'")
    result = _run(base, capsys, "status", "registered", None, 3)
    assert calls == READS and result["removed"] == []
    assert result["matched"] == [CURRENT, FORMER]
    current, former = result["registrations"]
    assert current["recognized"] and former["recognized"]
    assert current["working_directory"] == str(base) and former["working_directory"] == ""
    assert current["state"] == "Ready" and former["state"] == "Disabled"
    assert current["execute"] == "powershell.exe" and str(base / windows.WRAPPER_NAME) in current["arguments"]
    calls.clear()
    result = _run(base, capsys, "uninstall", "absent", None, 0)
    assert result["matched"] == result["removed"] == [CURRENT, FORMER]
    assert calls == READS + REMOVALS + READS


@requires_powershell
def test_absent_queries_and_unrelated_tasks(monkeypatch, base, capsys):
    calls = _scheduler(
        monkeypatch,
        base,
        r"""
        $items['unrelated'] = $items[$current]
        $items.Remove($current)
        $items[$former].TaskPath = '\Other\'
    """,
    )
    result = _run(base, capsys, "status", "absent", None, 0)
    assert calls == READS and result["matched"] == result["registrations"] == []


@requires_powershell
def test_partial_removal_reports_only_confirmed_absences(monkeypatch, base, capsys):
    calls = _scheduler(monkeypatch, base, mode="partial")
    result = _run(base, capsys, "uninstall", "failed", "remove_failed", 1)
    assert calls == READS + REMOVALS + READS
    assert result["removed"] == [CURRENT]
    assert FORMER in result["errors"][0] and "removal denied" in result["errors"][0]


@requires_powershell
def test_empty_workdir_on_current_name_only_for_claude(monkeypatch, base, capsys):
    _scheduler(monkeypatch, base, "$items.Remove($former); $items[$current].Actions[0].WorkingDirectory = ''")
    result = _run(base, capsys, "uninstall", "absent", None, 0)
    assert result["removed"] == [CURRENT]


@requires_powershell
def test_hermes_still_rejects_empty_workdir(base):
    script = windows.cleanup_script(HERMES, Layout.default(HERMES.host, base), remove=False)
    arguments = f'-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{base / windows.WRAPPER_NAME}"'
    setup = (
        "function Get-ScheduledTask { [CmdletBinding()] param()\n"
        f"[pscustomobject]@{{ TaskPath='\\memU\\'; TaskName='{HERMES.task_name}'; "
        f"Actions=@([pscustomobject]@{{ Execute='powershell.exe'; Arguments={windows._ps_quote(arguments)}; "
        "WorkingDirectory='' }) } }\n"
    )
    proc = windows._run_powershell(setup + script)
    assert proc.returncode == 1 and "Unrecognized legacy task action" in proc.stderr


@requires_powershell
@pytest.mark.parametrize("action", ["status", "uninstall"])
@pytest.mark.parametrize(
    "change",
    [
        "$items[$former].Actions[0].Execute = 'other.exe'",
        "$items[$former].Actions[0].Arguments += ' extra'",
        "$items[$former].Actions[0].WorkingDirectory = 'elsewhere'",
        "$items[$former].Actions *= 2",
        "$items[$former].Actions = @()",
    ],
)
def test_one_unknown_action_preserves_every_task(monkeypatch, base, capsys, action, change):
    calls = _scheduler(monkeypatch, base, "$items[$current].State = 'Running'\n" + change)
    result = _run(base, capsys, action, "failed", "unrecognized_action", 1)
    assert calls == READS
    assert result["removed"] == [] and result["matched"] == [CURRENT, FORMER]
    assert [item["recognized"] for item in result["registrations"]] == [True, False]
    assert FORMER in result["errors"][0]


@requires_powershell
def test_running_disables_only_future_triggers(monkeypatch, base, capsys):
    calls = _scheduler(monkeypatch, base, "$items[$former].State = 'Running'")
    result = _run(base, capsys, "uninstall", "failed", "running", 1)
    assert calls == [*READS, f"disable {FORMER}"]
    assert result["removed"] == [] and result["registrations"][1]["state"] == "Running"
    assert "retry" in result["errors"][0]


@requires_powershell
@pytest.mark.parametrize("user", ["SYSTEM", "OTHER\\someone"])
def test_foreign_principal_is_reported_and_preserved(monkeypatch, base, capsys, user):
    calls = _scheduler(monkeypatch, base, f"$items[$former].Principal.UserId = '{user}'")
    result = _run(base, capsys, "uninstall", "failed", "remove_failed", 1)
    assert calls == READS
    assert result["removed"] == [] and result["registrations"][1]["user_id"] == user
    assert user in result["errors"][0]


@requires_powershell
@pytest.mark.parametrize(
    ("mode", "reason", "expected"),
    [
        ("inspect", "inspect_failed", READS),
        ("denied", "remove_failed", [*READS, REMOVALS[0]]),
        ("remaining", "remove_failed", READS + REMOVALS + READS),
        ("readback", "inspect_failed", [*READS, *REMOVALS, READS[0]]),
    ],
)
def test_inspection_and_removal_failures(monkeypatch, base, capsys, mode, reason, expected):
    calls = _scheduler(monkeypatch, base, mode=mode)
    result = _run(base, capsys, "uninstall", "failed", reason, 2 if reason == "inspect_failed" else 1)
    assert calls == expected and result["removed"] == []
    assert result["registrations"][0]["task_name"] == CURRENT
