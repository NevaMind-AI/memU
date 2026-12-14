"""``memu-hermes`` — the Hermes Agent host adapter's command-line surface.

The shared host-adapter verbs handle retrieval and session processing. Hermes
installs native shell hooks (`pre_llm_call` for automatic retrieval with
``recall_sync = false`` async prefetch default, and `on_session_end` for
detached memorization) and removes legacy ``SOUL.md`` / ``skills/memu-retrieve``
instructions during installation.

Usage:
    memu-hermes install              # configure backend, install hooks, clean legacy artifacts
    memu-hermes uninstall            # remove memU hooks, legacy instructions, and legacy plugin
    memu-hermes recall-settings      # inspect hosts.hermes.recall_sync (default false)
    memu-hermes retrieve "<query>"    # retrieve memory manually
    memu-hermes remove-instruction   # remove legacy SOUL.md / memu-retrieve artifacts
    memu-hermes prepare               # slice new sessions into job files
    memu-hermes verify-resources      # filter the touched-file log (run by a job)
    memu-hermes commit                # submit what the agent produced back to memU
    memu-hermes doctor                # check config + store before relying on them
    memu-hermes docs install          # print the agent-facing install guide
    memu-hermes docs uninstall        # print the agent-facing removal guide
"""

from __future__ import annotations

import argparse
import platform
import sys
from dataclasses import replace
from typing import Any

from memu.hosts import hooks
from memu.hosts.bridging import Layout
from memu.hosts.hermes import hook, hook_install, install
from memu.hosts.hermes.sessions import HermesTranscriptSource, hermes_home, state_db_path
from memu.hosts.host_cli import HostSpec, run

HOST = "hermes"
SESSION_ID_ENV = "HERMES_SESSION_ID"

SOUL_MD = str(hermes_home() / "SOUL.md")
"""Hermes's identity file — the one file loaded from ``HERMES_HOME`` into every
session regardless of working directory, so the inject seam lands here.
(Project-level ``.hermes.md``/``AGENTS.md`` files are per-directory and would
miss sessions started elsewhere.)"""

# Retain the inline instruction commands for existing/manual installations.
# Hook installation manages the memu-memory plugin separately.


async def _cmd_legacy_schedule(args: argparse.Namespace) -> int:
    if platform.system() != "Windows":
        print(
            "Hermes legacy schedule inspection/removal is verified only on Windows. "
            "No cron, launchd or Hermes native cron tasks were inspected or removed.",
            file=sys.stderr,
        )
        return 1
    from memu.hosts import scheduling

    return scheduling.cleanup(SPEC, Layout.default(host=HOST, base=args.base_dir), remove=args.action == "uninstall")


def _register_extra(sub: Any) -> None:
    # Retain the old skill location only for migration/removal. New retrieval
    # instructions live entirely in the managed SOUL.md block.
    sub.choices["install-instruction"].description = "Install on-demand memU retrieval inline in SOUL.md"
    sub.choices["remove-instruction"].set_defaults(skills_dir=str(hermes_home() / "skills"))
    from memu.hosts.hermes import memorize_hook

    memorize_hook.register(sub)
    install.register(sub)
    hook_install.register(sub)
    p = sub.add_parser("schedule", help="Inspect/remove legacy Windows schedules (status/uninstall)")
    p.add_argument("action", choices=("status", "uninstall"))
    p.add_argument("--base-dir", default=SPEC.default_base_dir, help="memU working directory")
    p.set_defaults(handler=_cmd_legacy_schedule)


SPEC = HostSpec(
    host=HOST,
    display="Hermes",
    package="memu.hosts.hermes",
    task_name="memu-bridging-hermes",
    source_factory=HermesTranscriptSource,
    session_dir=str(state_db_path()),
    session_help="Hermes SQLite session store (state.db under HERMES_HOME)",
    instruction_path=SOUL_MD,
    schedule_backend="hook",
    session_id_env=SESSION_ID_ENV,
    hook=hooks.HookSpec(
        agent=hooks.HeadlessAgent(argv=("hermes", "chat", "--ignore-rules")),
        stream_output=hook.stream_agent,
    ),
    register_extra=_register_extra,
)


def main(argv: list[str] | None = None) -> int:
    # Resolve the active profile at invocation, including embedded callers that
    # change HERMES_HOME after importing this module.
    spec = replace(SPEC, instruction_path=str(hermes_home() / "SOUL.md"), session_dir=str(state_db_path()))
    return run(spec, argv)


if __name__ == "__main__":
    sys.exit(main())
