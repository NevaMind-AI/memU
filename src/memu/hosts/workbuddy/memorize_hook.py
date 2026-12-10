"""Detached WorkBuddy memorization through CodeBuddy headless CLI and hook-run."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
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
from memu.hosts.workbuddy.sessions import SESSION_DIR

SESSION_ENV = "WORKBUDDY_SESSION_ID"
AGENT_ENV = "MEMU_WORKBUDDY_AGENT"
_ALLOWED_EVENTS = frozenset({"Stop", "SessionEnd"})


def find_agent(selected: str | None = None) -> str | None:
    candidate = (selected or os.environ.get(AGENT_ENV, "")).strip()
    if candidate:
        expanded = Path(candidate).expanduser()
        if expanded.is_file():
            return str(expanded.resolve())
        return shutil.which(candidate)
    return shutil.which("codebuddy")


@contextlib.contextmanager
def memorize_run(layout: Layout) -> Iterator[bool]:
    with admission.memorize_run(layout) as admitted:
        if not admitted:
            yield False
            return
        updates = {SESSION_ENV: str(uuid4()), self_sessions.BRIDGING_RUN_ENV: "1"}
        previous = {key: os.environ.get(key) for key in updates}
        os.environ.update(updates)
        try:
            yield True
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


def stream_agent(argv: list[str], layout: Layout, prompt: str, timeout: int) -> None:
    errors: list[str] = []

    def inspect_line(line: str) -> None:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            return
        if not isinstance(event, dict):
            return
        for key in ("session_id", "sessionId"):
            value = event.get(key)
            if isinstance(value, str) and value.strip():
                self_sessions.remember(layout.self_sessions, value.strip())
                break
        if event.get("type") == "result" and event.get("is_error") is True:
            detail = event.get("errors") or event.get("result") or "unknown error"
            errors.append(str(detail))

    worker.stream_agent(
        [*argv, prompt],
        layout,
        "",
        timeout,
        env=dict(os.environ, **{self_sessions.BRIDGING_RUN_ENV: "1"}),
        on_output=inspect_line,
        stdin=subprocess.DEVNULL,
    )
    if errors:
        # CodeBuddy CLI exits 0 on execution/auth errors and reports failure in the result frame.
        raise RuntimeError(f"Headless agent reported error: {errors[-1]}")  # noqa: TRY003


def launch_background(args: argparse.Namespace) -> Path:
    agent = find_agent(getattr(args, "agent", None))
    if not agent:
        raise FileNotFoundError("codebuddy is not on PATH")  # noqa: TRY003
    layout = Layout.default("workbuddy", args.base_dir)
    layout.base.mkdir(parents=True, exist_ok=True)
    log_path = worker.new_log_path(layout.base).resolve()
    subprocess.Popen(  # noqa: S603
        [
            sys.executable,
            "-u",
            "-m",
            "memu.hosts.workbuddy.memorize_hook",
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
            raise ValueError("Expected a WorkBuddy Stop or SessionEnd event")  # noqa: TRY003, TRY301
        layout = Layout.default("workbuddy", args.base_dir)
        session_id = event.get("session_id")
        known_self = set(self_sessions.load(layout.self_sessions))
        if (
            os.environ.get(self_sessions.BRIDGING_RUN_ENV, "").strip()
            or not isinstance(session_id, str)
            or not session_id.strip()
            or session_id.strip() in known_self
        ):
            print(json.dumps({"suppressOutput": True}))
            return 0
        launch_background(args)
    except (OSError, ValueError, TypeError) as exc:
        print(f"memU WorkBuddy memorize hook failed: {exc}", file=sys.stderr)
    print(json.dumps({"suppressOutput": True}))
    return 0


def register(sub: Any) -> None:
    parser = sub.add_parser("memorize-hook", help="Start background memory processing on WorkBuddy Stop/SessionEnd")
    parser.add_argument("--base-dir", default="~/.memu/hosts/workbuddy")
    parser.add_argument("--session-dir", default=SESSION_DIR)
    parser.add_argument("--agent", default=None, help="Optional headless agent override (defaults to codebuddy)")
    parser.set_defaults(handler=_cmd_memorize_hook)


def main() -> int:
    from memu.hosts.host_cli import run
    from memu.hosts.workbuddy.cli import SPEC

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
