"""Detached Cursor memorization through the shared prepare/agent/commit pipeline."""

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
from memu.hosts.cursor import submissions
from memu.hosts.cursor.sessions import SESSION_DIR, CursorTranscriptSource
from memu.hosts.hooks import admission, worker

SESSION_ENV = "CURSOR_CONVERSATION_ID"
_ALLOWED_EVENTS = frozenset({"afterAgentResponse", "stop", "sessionEnd"})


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


def _remember_session(line: str, layout: Layout) -> None:
    try:
        event = json.loads(line)
    except json.JSONDecodeError:
        return
    if not isinstance(event, dict):
        return
    for key in ("session_id", "conversation_id"):
        value = event.get(key)
        if isinstance(value, str) and value.strip():
            self_sessions.remember(layout.self_sessions, value.strip())
            return


def stream_agent(argv: list[str], layout: Layout, prompt: str, timeout: int) -> None:
    worker.stream_agent(
        [*argv, prompt],
        layout,
        "",
        timeout,
        env=dict(os.environ, **{self_sessions.BRIDGING_RUN_ENV: "1"}),
        on_output=lambda line: _remember_session(line, layout),
        stdin=subprocess.DEVNULL,
    )


def launch_background(args: argparse.Namespace) -> Path:
    agent = shutil.which("cursor-agent")
    if not agent:
        raise FileNotFoundError("cursor-agent is not on PATH")  # noqa: TRY003
    layout = Layout.default("cursor", args.base_dir)
    layout.base.mkdir(parents=True, exist_ok=True)
    log_path = worker.new_log_path(layout.base).resolve()
    completion_args = []
    if receipt := getattr(args, "completion_receipt", None):
        completion_args = [
            "--completion-receipt",
            str(receipt.resolve()),
            "--completion-session",
            args.completion_session,
        ]
    subprocess.Popen(  # noqa: S603
        [
            sys.executable,
            "-u",
            "-m",
            "memu.hosts.cursor.memorize_hook",
            "--base-dir",
            str(layout.base.resolve()),
            "--session-dir",
            str(Path(args.session_dir).expanduser().resolve()),
            "--agent",
            agent,
            "--log-path",
            str(log_path),
            *completion_args,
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
            raise ValueError("Expected a Cursor response, stop, or sessionEnd event")  # noqa: TRY003, TRY301
        conversation_id = event.get("conversation_id")
        if (
            os.environ.get(self_sessions.BRIDGING_RUN_ENV, "").strip()
            or not isinstance(conversation_id, str)
            or not conversation_id.strip()
        ):
            print("{}")
            return 0
        base = Path(args.base_dir).expanduser()
        if event.get("hook_event_name") == "afterAgentResponse":
            receipt = submissions.record_response(base, event)
            if (
                receipt is not None
                and CursorTranscriptSource(args.session_dir).native_session_path(conversation_id) is None
            ):
                # A response may arrive on either side of the stop hook.
                receipt = next(
                    (
                        path
                        for suffix in (".json", ".pending", ".completed")
                        if (path := receipt.with_suffix(suffix)).is_file()
                    ),
                    None,
                )
            if receipt is None or not receipt.is_file():
                print("{}")
                return 0
            args.completion_receipt = receipt
            args.completion_session = conversation_id
        if event.get("hook_event_name") == "stop":
            try:
                args.completion_receipt = submissions.finish_prompt(base, event) or submissions.completed_receipt(
                    base, event
                )
                args.completion_session = conversation_id
            except OSError as exc:
                print(f"memU Cursor submission receipt failed: {exc}", file=sys.stderr)
        log_path = launch_background(args)
    except (OSError, ValueError, TypeError) as exc:
        print(f"memU Cursor memorize hook failed: {exc}", file=sys.stderr)
        print("{}")
        return 1
    print(json.dumps({"log_path": str(log_path)}))
    return 0


def register(sub: Any) -> None:
    parser = sub.add_parser("memorize-hook", help="Start background memory processing on Cursor turn completion")
    parser.add_argument("--base-dir", default="~/.memu/hosts/cursor")
    parser.add_argument("--session-dir", default=SESSION_DIR)
    parser.set_defaults(handler=_cmd_memorize_hook)


def main() -> int:
    from memu.hosts.cursor.cli import SPEC
    from memu.hosts.host_cli import run

    parser = argparse.ArgumentParser()
    for name in ("base-dir", "session-dir", "agent", "log-path"):
        parser.add_argument(f"--{name}", required=True)
    parser.add_argument("--completion-receipt", type=Path)
    parser.add_argument("--completion-session")
    args = parser.parse_args()
    code = 1
    with (
        Path(args.log_path).open("a", encoding="utf-8", buffering=1) as log,
        contextlib.redirect_stdout(log),
        contextlib.redirect_stderr(log),
    ):
        try:
            if args.completion_receipt is not None and args.completion_session:
                ready = submissions.wait_for_transcript(
                    args.completion_receipt, args.completion_session, session_dir=args.session_dir
                )
                # A response can be followed by tools or by another response.
                # Preserve the worker's cooldown for a confirmed reply.
                if not ready and args.completion_receipt.suffix in {".response", ".pending", ".json"}:
                    code = 0
                    return code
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
