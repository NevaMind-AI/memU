"""``memu-cursor`` — the Cursor host adapter's command-line surface."""

from __future__ import annotations

import sys
from typing import Any

from memu.hosts import hooks
from memu.hosts.cursor import hook_install, memorize_hook
from memu.hosts.cursor.sessions import SESSION_DIR, CursorTranscriptSource
from memu.hosts.host_cli import HostSpec, run

HOST = "cursor"
SESSION_ID_ENV = "CURSOR_CONVERSATION_ID"

AGENTS_MD = "./AGENTS.md"
"""Project-level instruction fallback; hooks handle prompt retrieval and memorization."""


def _register_extra(sub: Any) -> None:
    hook_install.register(sub)


SPEC = HostSpec(
    host=HOST,
    display="Cursor",
    package="memu.hosts.cursor",
    task_name="memu-bridging-cursor",
    source_factory=CursorTranscriptSource,
    session_dir=SESSION_DIR,
    session_help="Cursor transcript root (agent-transcripts dir and IDE Composer state.vscdb)",
    instruction_path=AGENTS_MD,
    schedule_backend="hook",
    session_id_env=SESSION_ID_ENV,
    needs_headless_auth=True,
    hook=hooks.HookSpec(
        agent=hooks.HeadlessAgent(argv=("cursor-agent", "--trust", "--output-format", "stream-json", "-p")),
        stream_output=memorize_hook.stream_agent,
    ),
    register_extra=_register_extra,
    install_hint=(
        "  Install the standalone Cursor Agent CLI:\n"
        "    irm 'https://cursor.com/install?win32=true' | iex\n"
        "    # macOS/Linux/WSL:  curl https://cursor.com/install -fsSL | bash\n"
        "  Then re-run from a NEW terminal - this shell's PATH may predate the install."
    ),
    auth_hint=(
        "    sign in to the Cursor IDE on this machine (the CLI reuses that account\n"
        "    session), or run `cursor-agent login` once. Note: custom-provider (BYOK)\n"
        "    models do not work in the CLI - runs bill the Cursor account's plan,"
    ),
)


def main(argv: list[str] | None = None) -> int:
    return run(SPEC, argv)


if __name__ == "__main__":
    sys.exit(main())
