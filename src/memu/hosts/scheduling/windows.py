r"""Inspect and remove legacy memU bridging tasks from Windows Task Scheduler.

All hosts have migrated memorization from scheduled tasks to host hooks or
extensions. This module retains only the Windows-only cleanup helpers needed to
remove previously registered ``\memU\<task_name>`` tasks and generated wrapper
artifacts during installation migration and uninstall.
"""

from __future__ import annotations

import platform
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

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


def unregister_if_present_script(task_name: str) -> str:
    quoted_name = _ps_quote(task_name)
    quoted_path = _ps_quote(TASK_PATH)
    return (
        f"if (Get-ScheduledTask -TaskName {quoted_name} -TaskPath {quoted_path} -ErrorAction SilentlyContinue) "
        f"{{ Unregister-ScheduledTask -TaskName {quoted_name} -TaskPath {quoted_path} -Confirm:$false }}"
    )


def _require_windows() -> None:
    if platform.system() != "Windows":
        msg = "the Windows Task Scheduler backend is only usable on Windows"
        raise RuntimeError(msg)


def _run_powershell(script: str) -> subprocess.CompletedProcess[str]:
    # Windows PowerShell writes redirected output in the console code page (GBK on
    # zh-CN Windows), so a localized error message decoded as UTF-8 is unreadable.
    # Switch the console before the script prints anything.
    utf8_output = "try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}; "
    argv = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", utf8_output + script]
    return subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace")  # noqa: S603


def _paths(layout: Layout) -> tuple[Path, Path, Path, Path]:
    base = layout.base
    return base / WRAPPER_NAME, base / PROMPT_NAME, base / LOG_NAME, base / f".schedule.{layout.host}.json"


def uninstall(spec: HostSpec, layout: Layout) -> int:
    """Remove the legacy task and recognized former names, then clean generated artifacts."""
    _require_windows()
    for task_name in (*spec.former_task_names, spec.task_name):
        proc = _run_powershell(unregister_if_present_script(task_name))
        if proc.returncode == 0:
            print(f"removed '{task_name}'")
        else:
            print(f"warning: could not remove '{task_name}': {proc.stderr.strip()}", file=sys.stderr)

    wrapper, prompt_file, _log, registry = _paths(layout)
    for artifact in (wrapper, prompt_file, registry):
        artifact.unlink(missing_ok=True)
    print(f"  (kept the run log {layout.base / LOG_NAME} if present)")
    return 0


def cleanup_script(spec: HostSpec, layout: Layout, *, remove: bool) -> str:
    """Inspect exact legacy identities and actions; verify absence after removal."""
    names = ", ".join(_ps_quote(name) for name in spec.all_task_names)
    wrapper = layout.base / WRAPPER_NAME
    arguments = f'-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{wrapper}"'
    return "\n".join([
        "$ErrorActionPreference = 'Stop'",
        "try {",
        f"$names = @({names})",
        f"$tasks = @(Get-ScheduledTask -ErrorAction Stop | Where-Object {{ $_.TaskPath -eq {_ps_quote(TASK_PATH)} "
        "-and $_.TaskName -in $names })",
        "foreach ($task in $tasks) {",
        f"if ($task.Actions.Count -ne 1 -or $task.Actions[0].Execute -ne 'powershell.exe' "
        f"-or $task.Actions[0].Arguments -ne {_ps_quote(arguments)} "
        f"-or $task.Actions[0].WorkingDirectory -ne {_ps_quote(str(layout.base))}) "
        "{ throw ('Unrecognized legacy task action: ' + $task.TaskName) }",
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


def cleanup(spec: HostSpec, layout: Layout, *, remove: bool) -> int:
    """Fail closed on inspection, ownership, removal or readback errors; keep files."""
    _require_windows()
    proc = _run_powershell(cleanup_script(spec, layout, remove=remove))
    if proc.returncode:
        print(f"error: legacy schedule inspection/removal failed: {proc.stderr.strip()}", file=sys.stderr)
        return 1
    print(proc.stdout.strip())
    return 0
