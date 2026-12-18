"""``memu-claude-code`` — the Claude Code host adapter's command-line surface.

The verbs are the shared host-adapter surface (:mod:`memu.hosts.host_cli`); this
module is the Claude Code declaration: where its sessions live, and which file
its standing instruction lands in.

Usage:
    memu-claude-code retrieve "<query>"    # the inject seam — what the agent runs each turn
    memu-claude-code install-instruction   # the inject seam — patch ~/.claude/CLAUDE.md to run it
    memu-claude-code prepare               # slice new sessions into job files
    memu-claude-code verify-resources      # filter the touched-file log (run by a job)
    memu-claude-code commit                # submit what the agent produced back to memU
    memu-claude-code doctor                # check config + store before relying on them
    memu-claude-code cowork verify         # verify Cowork discovery and composition
    memu-claude-code docs install          # print the agent-facing install guide
    memu-claude-code docs uninstall        # print the agent-facing removal guide
"""

from __future__ import annotations

import argparse
import platform
import sys
from typing import Any

from memu.hosts import hooks
from memu.hosts.bridging import Layout
from memu.hosts.claude_code import auth, cowork_cmd, install, memorize_hook, prompt_hook, uninstall
from memu.hosts.claude_code.desktop_sessions import ClaudeDesktopTranscriptSource
from memu.hosts.claude_code.sessions import SESSION_DIR
from memu.hosts.host_cli import HostSpec, run

HOST = "claude-code"

CLAUDE_MD = "~/.claude/CLAUDE.md"
"""Claude Code's global memory file — loaded into every session across every
project, so the inject seam lands here. (Project-level CLAUDE.md files exist too,
but the instruction belongs at the level retrieval works at: the user.)"""

SKILLS_DIR = "~/.claude/skills"
"""Claude Code's personal skills directory. Because it exists, the CLAUDE.md block
is a pointer and the retrieval procedure itself is installed here as a skill."""

SESSION_ID_ENV = "CLAUDE_CODE_SESSION_ID"
"""Claude Code exports the running session's id to every tool subprocess, headless
``claude -p`` runs included — verified on 2.1.220. Its value is the transcript's
file name (``<projects>/<escaped cwd>/<sessionId>.jsonl``), which is exactly what
:meth:`TranscriptSource.session_id` reads back, so the bridging run can recognise
its own session without matching any content (#606)."""


async def _cmd_legacy_schedule(args: argparse.Namespace) -> int:
    if platform.system() == "Darwin":
        from memu.hosts.scheduling import macos

        return macos.cleanup(remove=args.action == "uninstall")
    if platform.system() == "Windows":
        from memu.hosts import scheduling

        return scheduling.cleanup(
            SPEC, Layout.default(host=HOST, base=args.base_dir), remove=args.action == "uninstall"
        )
    if args.action == "status":
        print("Legacy schedule status is available only on macOS and Windows.", file=sys.stderr)
        return 1
    print(
        "Remove previously configured cron/launchd memU schedules manually. "
        "No scheduled tasks were inspected or removed.",
        file=sys.stderr,
    )
    return 1


def _register_extra(sub: Any) -> None:
    auth.register(sub)
    install.register(sub)
    uninstall.register(sub)
    cowork_cmd.register(sub)
    prompt_hook.register(sub)
    memorize_hook.register(sub)
    p = sub.add_parser("schedule", help="Inspect/remove legacy schedules on Windows and macOS (status/uninstall)")
    actions = ("status", "uninstall") if platform.system() in {"Darwin", "Windows"} else ("uninstall",)
    p.add_argument("action", choices=actions)
    p.add_argument(
        "--base-dir", default=SPEC.default_base_dir, help=f"memU working directory ({SPEC.default_base_dir})"
    )
    p.set_defaults(handler=_cmd_legacy_schedule)


SPEC = HostSpec(
    host=HOST,
    display="Claude Code",
    package="memu.hosts.claude_code",
    task_name="memu-bridging-claude-code",
    former_task_names=("memu-remember-claude-code",),
    source_factory=ClaudeDesktopTranscriptSource,
    session_dir=SESSION_DIR,
    session_help="Claude Code session log (one project dir per escaped cwd)",
    instruction_path=CLAUDE_MD,
    skills_dir=SKILLS_DIR,
    schedule_backend="hook",
    session_id_env=SESSION_ID_ENV,
    hook=hooks.HookSpec(
        agent=hooks.HeadlessAgent(argv=("claude", "-p", "--dangerously-skip-permissions")),
        stream_output=memorize_hook.stream_agent,
    ),
    register_extra=_register_extra,
    install_hint=(
        "  Install a standalone claude:\n"
        "    winget install Anthropic.ClaudeCode\n"
        "    # or:  irm https://claude.ai/install.ps1 | iex\n"
        "    # or:  npm install -g @anthropic-ai/claude-code"
    ),
)


def main(argv: list[str] | None = None) -> int:
    return run(SPEC, argv)


if __name__ == "__main__":
    sys.exit(main())
