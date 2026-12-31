r"""Inspect and remove legacy memU bridging tasks from Windows Task Scheduler.

All hosts have migrated memorization from scheduled tasks to host hooks or
extensions. This module retains only the Windows-only cleanup helpers needed to
remove previously registered ``\memU\<task_name>`` tasks and generated wrapper
artifacts during installation migration and uninstall.
"""

from __future__ import annotations

import json
import platform
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ValidationError

if TYPE_CHECKING:
    from memu.hosts.bridging import Layout
    from memu.hosts.host_cli import HostSpec

# Task Scheduler folder that namespaced legacy memU tasks so cleanup inspects only ours.
TASK_PATH = "\\memU\\"
"""Internal Task Scheduler namespace; user-facing output shows only task names."""

WRAPPER_NAME = "memu-bridge.ps1"
PROMPT_NAME = "bridge-prompt.txt"
LOG_NAME = "bridge.log"


def _ps_quote(value: str) -> str:
    """``value`` as a PowerShell single-quoted literal, doubling any ``'``."""
    return "'" + value.replace("'", "''") + "'"


def _require_windows() -> None:
    if platform.system() != "Windows":
        msg = "the Windows Task Scheduler backend is only usable on Windows"
        raise RuntimeError(msg)


def _run_powershell(script: str) -> subprocess.CompletedProcess[str]:
    argv = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script]
    return subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace")  # noqa: S603


def _paths(layout: Layout) -> tuple[Path, Path, Path, Path]:
    base = layout.base
    return base / WRAPPER_NAME, base / PROMPT_NAME, base / LOG_NAME, base / f".schedule.{layout.host}.json"


def uninstall(spec: HostSpec, layout: Layout) -> int:
    """Keep callers of the old removal entry point on the verified path."""
    return cleanup(spec, layout, remove=True)


def _action_mismatch(layout: Layout, *, allow_empty_workdir: bool = False) -> str:
    wrapper = layout.base / WRAPPER_NAME
    arguments = f'-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{wrapper}"'
    workdir = f"$task.Actions[0].WorkingDirectory -ne {_ps_quote(str(layout.base))}"
    if allow_empty_workdir:
        # The first Claude Code installer (#546) omitted WorkingDirectory until #571.
        workdir = f"({workdir} -and ![string]::IsNullOrEmpty($task.Actions[0].WorkingDirectory))"
    return (
        "$task.Actions.Count -ne 1 -or $task.Actions[0].Execute -ne 'powershell.exe' "
        f"-or $task.Actions[0].Arguments -ne {_ps_quote(arguments)} -or {workdir}"
    )


# Query one exact identity at a time. Get-ScheduledTask raises ObjectNotFound for
# an empty exact query. Only its no-match error is proof of absence.
_INSPECT_CLAUDE = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
function Get-LegacyTask($name) {
    try {
        Get-ScheduledTask -TaskPath $taskPath -TaskName $name -ErrorAction Stop |
            Where-Object { $_.TaskPath -eq $taskPath -and $_.TaskName -eq $name }
    } catch {
        if ($_.FullyQualifiedErrorId -ne 'CmdletizationQuery_NotFound,Get-ScheduledTask') {
            throw "Could not inspect $name. $($_.Exception.Message)"
        }
    }
}

$result = @{ registrations = @(); removed = @(); errors = @(); reason = $null; verified_absent = $false }
$failure = 'inspect_failed'
try {
    $tasks = @()
    foreach ($name in $names) {
        foreach ($task in (Get-LegacyTask $name)) {
            $tasks += $task
            $action = @($task.Actions)[0]
            $recognized = Test-LegacyAction $task
            $result.registrations += @{
                task_name = $task.TaskName
                state = [string]$task.State
                user_id = [string]$task.Principal.UserId
                execute = [string]$action.Execute
                arguments = [string]$action.Arguments
                working_directory = [string]$action.WorkingDirectory
                recognized = $recognized
            }
            if (!$recognized) {
                $result.reason = 'unrecognized_action'
                $result.errors += "$name has an unrecognized action (action count: $($task.Actions.Count)). Check --base-dir."
            }
        }
    }
    $result.verified_absent = $tasks.Count -eq 0
"""

_REMOVE_CLAUDE = r"""
    if ($tasks.Count -and !$result.reason) {
        $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
        $accounts = @($identity.Name, $identity.User.Value, ($identity.Name -split '\\')[-1])
        foreach ($task in $tasks) {
            $user = $task.Principal.UserId
            if ($identity.IsSystem -or !$user -or $user -notin $accounts) {
                $result.reason = 'remove_failed'
                $result.errors += "$($task.TaskName) runs as '$user'. Only the current user's tasks can be removed."
            }
        }
    }
    if ($tasks.Count -and !$result.reason) {
        $failure = 'remove_failed'
        $running = @($tasks | Where-Object { $_.State -eq 'Running' })
        if ($running.Count) {
            foreach ($task in $running) {
                Disable-ScheduledTask -InputObject $task -ErrorAction Stop | Out-Null
                $result.reason = 'running'
                $result.errors += "$($task.TaskName) is running. Future triggers disabled. Wait for it to finish and retry."
            }
        } else {
            $unregistered = @()
            foreach ($task in $tasks) {
                try {
                    Unregister-ScheduledTask -InputObject $task -Confirm:$false -ErrorAction Stop | Out-Null
                    $unregistered += $task.TaskName
                } catch {
                    $result.reason = 'remove_failed'
                    $result.errors += "Could not unregister $($task.TaskName). $($_.Exception.Message)"
                    break
                }
            }
            if ($unregistered.Count) {
                $failure = 'inspect_failed'
                $remaining = @(foreach ($name in $names) { Get-LegacyTask $name })
                $result.removed = @($unregistered | Where-Object { $_ -notin $remaining.TaskName })
                $result.verified_absent = $remaining.Count -eq 0
                foreach ($task in $remaining) {
                    $result.reason = 'remove_failed'
                    $result.errors += "$($task.TaskName) is still registered after removal."
                }
            }
        }
    }
"""

_REPORT_CLAUDE = r"""
} catch {
    $result.reason = $failure
    $result.errors += $_.Exception.Message
}
$result | ConvertTo-Json -Depth 4 -Compress
"""


def cleanup_script(spec: HostSpec, layout: Layout, *, remove: bool) -> str:
    """Inspect exact legacy identities and actions; verify absence after removal."""
    names = ", ".join(_ps_quote(name) for name in spec.all_task_names)
    if spec.host == "claude-code":
        return "\n".join([
            f"$names = @({names})",
            f"$taskPath = {_ps_quote(TASK_PATH)}",
            f"function Test-LegacyAction($task) {{ !({_action_mismatch(layout, allow_empty_workdir=True)}) }}",
            _INSPECT_CLAUDE,
            _REMOVE_CLAUDE if remove else "",
            _REPORT_CLAUDE,
        ])
    return "\n".join([
        "$ErrorActionPreference = 'Stop'",
        "try {",
        f"$names = @({names})",
        f"$tasks = @(Get-ScheduledTask -ErrorAction Stop | Where-Object {{ $_.TaskPath -eq {_ps_quote(TASK_PATH)} "
        "-and $_.TaskName -in $names })",
        "foreach ($task in $tasks) {",
        f"if ({_action_mismatch(layout)}) {{ throw ('Unrecognized legacy task action: ' + $task.TaskName) }}",
        "}",
        *(
            [
                "foreach ($task in $tasks) {",
                "Unregister-ScheduledTask -InputObject $task -Confirm:$false -ErrorAction Stop",
                "}",
                f"$remaining = @(Get-ScheduledTask -ErrorAction Stop | Where-Object {{ $_.TaskPath -eq {_ps_quote(TASK_PATH)} "
                "-and $_.TaskName -in $names })",
                "if ($remaining.Count) { throw 'Legacy task removal readback failed' }",
            ]
            if remove
            else []
        ),
        "@{ task_names = @($tasks | ForEach-Object { $_.TaskName }); "
        f"matched = $tasks.Count; removed = {'$tasks.Count' if remove else '0'}; "
        f"verified_absent = {'$true' if remove else '($tasks.Count -eq 0)'} }} | ConvertTo-Json -Compress",
        "} catch { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }",
    ])


class _Registration(BaseModel):
    task_name: str
    state: str
    user_id: str
    execute: str
    arguments: str
    working_directory: str
    recognized: bool


class _Report(BaseModel):
    registrations: list[_Registration]
    removed: list[str]
    errors: list[str]
    reason: Literal["inspect_failed", "unrecognized_action", "running", "remove_failed"] | None
    verified_absent: bool


def _read_report(script: str, *, remove: bool) -> _Report:
    proc = _run_powershell(script)
    if proc.returncode:
        raise RuntimeError(proc.stderr.strip() or f"PowerShell exited with code {proc.returncode}")
    report = _Report.model_validate_json(proc.stdout, strict=True)
    if report.reason:
        return report
    matched = [item.task_name for item in report.registrations]
    if remove:
        complete = report.verified_absent and report.removed == matched
    else:
        complete = not report.removed and report.verified_absent == (not matched)
    if not complete or report.errors or any(not item.recognized for item in report.registrations):
        msg = "incomplete PowerShell result"
        raise ValueError(msg)
    return report


def _claude_cleanup(script: str, layout: Layout, *, remove: bool) -> int:
    try:
        report = _read_report(script, remove=remove)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        message = "invalid PowerShell output" if isinstance(exc, ValidationError) else str(exc)
        report = _Report(
            registrations=[],
            removed=[],
            errors=[f"Could not inspect legacy tasks: {message}"],
            reason="inspect_failed",
            verified_absent=False,
        )

    if remove and report.verified_absent and not report.reason:
        wrapper, prompt, _log, registry = _paths(layout)
        try:
            for artifact in (wrapper, prompt, registry):
                artifact.unlink(missing_ok=True)
        except OSError as exc:
            report.reason = "remove_failed"
            report.errors.append(str(exc))

    print(
        json.dumps({
            "status": "failed" if report.reason else "absent" if report.verified_absent else "registered",
            "reason": report.reason,
            "matched": [item.task_name for item in report.registrations],
            "removed": report.removed,
            "registrations": [item.model_dump() for item in report.registrations],
            "errors": report.errors,
        })
    )
    for error in report.errors:
        print(error, file=sys.stderr)
    if report.reason:
        return 2 if report.reason == "inspect_failed" else 1
    return 0 if report.verified_absent else 3


def cleanup(spec: HostSpec, layout: Layout, *, remove: bool) -> int:
    """Inspect legacy actions, verify removal and preserve retry files on failure."""
    _require_windows()
    script = cleanup_script(spec, layout, remove=remove)
    if spec.host == "claude-code":
        return _claude_cleanup(script, layout, remove=remove)
    proc = _run_powershell(script)
    if proc.returncode:
        print(f"error: legacy schedule inspection/removal failed: {proc.stderr.strip()}", file=sys.stderr)
        return 1
    print(proc.stdout.strip())
    return 0
