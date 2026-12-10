"""``memu-workbuddy`` — the WorkBuddy host adapter's command-line surface."""

from __future__ import annotations

import sys
from typing import Any

from memu.hosts import hooks
from memu.hosts.host_cli import HostSpec, run
from memu.hosts.workbuddy import hook_install, memorize_hook
from memu.hosts.workbuddy.sessions import SESSION_DIR, WorkBuddyTranscriptSource

HOST = "workbuddy"
SESSION_ID_ENV = "WORKBUDDY_SESSION_ID"

SOUL_MD = "~/.workbuddy/SOUL.md"
"""Legacy global behavior instruction fallback; hooks handle prompt retrieval and memorization."""

MEMORY_MD = "~/.workbuddy/MEMORY.md"
"""Legacy inject target migrated or cleaned up by instruction/install flows."""


def _register_extra(sub: Any) -> None:
    hook_install.register(sub)


SPEC = HostSpec(
    host=HOST,
    display="WorkBuddy",
    package="memu.hosts.workbuddy",
    task_name="memu-bridging-workbuddy",
    source_factory=WorkBuddyTranscriptSource,
    session_dir=SESSION_DIR,
    session_help="WorkBuddy session log (one project dir per escaped cwd)",
    instruction_path=SOUL_MD,
    legacy_instruction_paths=(MEMORY_MD,),
    schedule_backend="hook",
    session_id_env=SESSION_ID_ENV,
    needs_headless_auth=False,
    hook=hooks.HookSpec(
        agent=hooks.HeadlessAgent(argv=("codebuddy", "-p", "--output-format", "stream-json", "--verbose", "-y")),
        stream_output=memorize_hook.stream_agent,
    ),
    register_extra=_register_extra,
    install_hint=(
        "  Install the standalone CodeBuddy CLI (shares WorkBuddy's engine & login):\n"
        "    npm install -g @tencent-ai/codebuddy-code\n"
        "  Or pass --agent PATH / MEMU_WORKBUDDY_AGENT to point at a compatible headless agent."
    ),
    auth_hint=(
        "    Sign in inside the WorkBuddy desktop app, run `/login` inside `codebuddy`,\n"
        "    or export CODEBUDDY_API_KEY / CODEBUDDY_AUTH_TOKEN."
    ),
)


def main(argv: list[str] | None = None) -> int:
    return run(SPEC, argv)


if __name__ == "__main__":
    sys.exit(main())
