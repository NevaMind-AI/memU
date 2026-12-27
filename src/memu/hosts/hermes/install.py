"""Configure Hermes automatic retrieval (`pre_llm_call`) and memorization (`on_session_end`) hooks."""

from __future__ import annotations

import argparse
import platform
import shutil
from dataclasses import replace
from pathlib import Path
from typing import Any

from memu.hosts import installation as lifecycle
from memu.hosts import instruction
from memu.hosts.hermes import hook_install
from memu.hosts.hermes.sessions import hermes_home, state_db_path
from memu.hosts.hooks.admission import workspace_lock

STAGES = ("检查安装条件", "准备 memU 与记忆后端", "配置并检查 Hermes hooks")


async def _command(argv: list[str]) -> int:
    from memu.hosts.hermes.cli import SPEC
    from memu.hosts.host_cli import build_parser

    spec = replace(SPEC, instruction_path=str(hermes_home() / "SOUL.md"), session_dir=str(state_db_path()))
    args = build_parser(spec).parse_args(argv)
    return int(await args.handler(args))


def _check_cleanup() -> None:
    lifecycle.check_cleanup(hermes_home(), "memu-hermes", "SOUL.md")


async def _stage(stage: int, args: argparse.Namespace) -> None:
    if stage == 1:
        executable = shutil.which("hermes")
        if not executable:
            raise lifecycle.Blocked("Hermes was not found on PATH; open a terminal where hermes is available.")  # noqa: TRY003
        hook_install.target()
        _check_cleanup()
        print(f"   Hermes: {executable}")
    elif stage == 2:
        await lifecycle.backend(args, _command)
    else:
        lock = hook_install.home() / ".memu-hooks-lock"
        lock.mkdir(parents=True, exist_ok=True)
        with workspace_lock(lock) as acquired:
            if not acquired:
                raise lifecycle.Blocked("Another Hermes installation update is running; retry later.")  # noqa: TRY003
            _check_cleanup()
            # Verify replacement memorize trigger before removing legacy Windows tasks.
            hook_install.configure_memorize(Path(args.base_dir))
            if platform.system() == "Windows" and await _command([
                "schedule",
                "uninstall",
                "--base-dir",
                str(args.base_dir),
            ]):
                raise lifecycle.Blocked("Legacy Windows schedule cleanup failed; hooks were not finalized.")  # noqa: TRY003
            hook_install.remove_legacy_plugin()
            hook_install.configure_prompt_hook(Path(args.base_dir))
            instruction.cleanup(
                [hermes_home() / "SOUL.md"],
                "memu-hermes",
                skills_dir=hermes_home() / "skills",
            )


async def run(args: argparse.Namespace) -> int:
    return await lifecycle.run(
        args,
        host="hermes",
        stages=STAGES,
        execute=_stage,
        welcome="\nWelcome to memU · Hermes",
        completion={
            "hook_verification": "hermes_shell_hooks_readback",
            "hooks": ["pre_llm_call", "on_session_end"],
            "recall_sync_default": False,
            "restart_required": True,
            "notice": (
                "Start a fresh Hermes session to load memU hooks (async prefetch recall_sync=false by default). "
                "Restart running Hermes processes after legacy plugin removal. Non-Windows and Hermes native cron "
                "schedules require separate cleanup."
            ),
        },
    )


def register(sub: Any) -> None:
    parser = sub.add_parser("install", help="Configure the backend and Hermes pre_llm_call/on_session_end hooks")
    lifecycle.add_arguments(parser, "hermes", install_missing=False)
    parser.set_defaults(handler=run)
