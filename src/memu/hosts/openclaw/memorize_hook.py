"""Detached OpenClaw memorization through the shared prepare/agent/commit pipeline."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import traceback
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

from memu.hosts.bridging import Layout, self_sessions
from memu.hosts.hooks import admission, worker
from memu.hosts.openclaw.sessions import SESSION_DIR

_ALLOWED_EVENTS = frozenset({
    "agent_end",
    "session_end",
    "openclaw_internal",
    "agent:bootstrap",
    "message:sent",
    "command",
    "session:auto-reset",
})
_NON_PERSON_KEY_RE = re.compile(r"(^|:)(subagent|cron|boot|acp|hook|explicit):|:explicit:model-run-|^hook:")


def is_person_session_key(session_key: str) -> bool:
    return not session_key or _NON_PERSON_KEY_RE.search(session_key) is None


@contextlib.contextmanager
def memorize_run(layout: Layout) -> Iterator[bool]:
    with admission.memorize_run(layout) as admitted:
        if not admitted:
            yield False
            return
        previous = os.environ.get(self_sessions.BRIDGING_RUN_ENV)
        os.environ[self_sessions.BRIDGING_RUN_ENV] = "1"
        try:
            yield True
        finally:
            if previous is None:
                os.environ.pop(self_sessions.BRIDGING_RUN_ENV, None)
            else:
                os.environ[self_sessions.BRIDGING_RUN_ENV] = previous


def stream_agent(argv: list[str], layout: Layout, prompt: str, timeout: int) -> None:
    worker_id = f"memu-bridging-{uuid4()}"
    self_sessions.remember(layout.self_sessions, f"main/{worker_id}")
    registered = {f"main/{worker_id}"}

    def capture(line: str) -> None:
        try:
            event = json.loads(line)
        except ValueError:
            return
        if not isinstance(event, dict):
            return
        agent_id = event.get("agentId") or event.get("agent_id") or "main"
        session_id = event.get("sessionId") or event.get("session_id")
        if isinstance(session_id, str) and session_id.strip():
            scoped = f"{agent_id}/{session_id}"
            if scoped not in registered:
                self_sessions.remember(layout.self_sessions, scoped)
                registered.add(scoped)

    worker.stream_agent(
        [*argv, "--session-id", worker_id, "--message", prompt],
        layout,
        "",
        timeout,
        env=dict(os.environ, **{self_sessions.BRIDGING_RUN_ENV: "1"}),
        on_output=capture,
        stdin=subprocess.DEVNULL,
    )


def launch_background(args: argparse.Namespace) -> Path:
    agent = shutil.which("openclaw")
    if not agent:
        raise FileNotFoundError("openclaw is not on PATH")  # noqa: TRY003
    layout = Layout.default("openclaw", args.base_dir)
    layout.base.mkdir(parents=True, exist_ok=True)
    log_path = worker.new_log_path(layout.base).resolve()
    subprocess.Popen(  # noqa: S603
        [
            sys.executable,
            "-u",
            "-m",
            "memu.hosts.openclaw.memorize_hook",
            "--base-dir",
            str(layout.base.resolve()),
            "--session-dir",
            str(Path(args.session_dir).expanduser().resolve()),
            "--agent",
            agent,
            "--log-path",
            str(log_path),
        ],
        cwd=layout.base,
        env=dict(os.environ),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=sys.platform != "win32",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0,
    )
    return log_path


async def _cmd_memorize_hook(args: argparse.Namespace) -> int:
    try:
        event = json.load(sys.stdin)
        if not isinstance(event, dict) or event.get("hook_event_name") not in _ALLOWED_EVENTS:
            raise ValueError("Expected an OpenClaw hook event")  # noqa: TRY003, TRY301
        session_key = event.get("session_key") or ""
        agent_id = event.get("agent_id") or "main"
        session_id = event.get("session_id") or ""
        if not isinstance(session_key, str) or not isinstance(agent_id, str) or not isinstance(session_id, str):
            raise TypeError("OpenClaw hook session fields must be strings")  # noqa: TRY003, TRY301
        layout = Layout.default("openclaw", args.base_dir)
        known_self = set(self_sessions.load(layout.self_sessions))
        scoped_id = f"{agent_id}/{session_id}" if session_id.strip() else ""
        if (
            os.environ.get(self_sessions.BRIDGING_RUN_ENV, "").strip()
            or not is_person_session_key(session_key)
            or (scoped_id and scoped_id in known_self)
        ):
            print("{}")
            return 0
        log_path = launch_background(args)
    except (OSError, ValueError, TypeError) as exc:
        print(f"memU OpenClaw memorize hook failed: {exc}", file=sys.stderr)
        print("{}")
        return 1
    print(json.dumps({"log_path": str(log_path)}))
    return 0


def register(sub: Any) -> None:
    parser = sub.add_parser("memorize-hook", help="Start background memory processing from an OpenClaw hook event")
    parser.add_argument("--base-dir", default="~/.memu/hosts/openclaw")
    parser.add_argument("--session-dir", default=SESSION_DIR)
    parser.set_defaults(handler=_cmd_memorize_hook)


def main() -> int:
    from memu.hosts.host_cli import run
    from memu.hosts.openclaw.cli import SPEC

    parser = argparse.ArgumentParser()
    for name in ("base-dir", "session-dir", "agent", "log-path"):
        parser.add_argument(f"--{name}", required=True)
    args = parser.parse_args()
    code = 1
    with (
        Path(args.log_path).open("a", encoding="utf-8", buffering=1) as log,
        contextlib.redirect_stdout(log),
        contextlib.redirect_stderr(log),
    ):
        try:
            code = run(
                SPEC,
                [
                    "hook-run",
                    "--base-dir",
                    args.base_dir,
                    "--session-dir",
                    args.session_dir,
                    "--agent",
                    args.agent,
                ],
            )
        except BaseException:
            traceback.print_exc()
            raise
        else:
            return code
        finally:
            print(f"=== MEMORIZE exit={code} ===", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
