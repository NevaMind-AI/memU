"""``memu-openclaw`` — the OpenClaw host adapter's command-line surface."""

from __future__ import annotations

import sys
from typing import Any

from memu.hosts import hooks
from memu.hosts.host_cli import HostSpec, run
from memu.hosts.openclaw import hook_install, memorize_hook
from memu.hosts.openclaw.sessions import SESSION_DIR, OpenClawTranscriptSource

HOST = "openclaw"

AGENTS_MD = "~/.openclaw/workspace/AGENTS.md"
"""Legacy workspace instruction fallback; OpenClaw plugin hooks handle retrieval and memorization."""

SKILLS_DIR = "~/.openclaw/skills"
"""OpenClaw's managed skills directory."""


def _register_extra(sub: Any) -> None:
    hook_install.register(sub)
    for command in ("install-memorize-skill", "remove-memorize-skill"):
        sub.choices[command].set_defaults(skills_dir=str(hook_install.openclaw_home() / "skills"))


SPEC = HostSpec(
    host=HOST,
    display="OpenClaw",
    package="memu.hosts.openclaw",
    task_name="memu-bridging-openclaw",
    former_task_names=("memu-remember", "memu-bridging"),
    source_factory=OpenClawTranscriptSource,
    session_dir=SESSION_DIR,
    session_help="OpenClaw agents dir holding each agent's transcript store (SQLite, or legacy sessions/*.jsonl)",
    instruction_path=AGENTS_MD,
    skills_dir=SKILLS_DIR,
    register_extra=_register_extra,
    schedule_backend="hook",
    hook=hooks.HookSpec(
        agent=hooks.HeadlessAgent(argv=("openclaw", "agent", "--json")),
        stream_output=memorize_hook.stream_agent,
    ),
)


def main(argv: list[str] | None = None) -> int:
    return run(SPEC, argv)


if __name__ == "__main__":
    sys.exit(main())
