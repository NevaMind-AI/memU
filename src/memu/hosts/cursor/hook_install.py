"""Manage memU hooks in Cursor's hooks.json; preserve unrelated hooks."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

from memu.hosts import installation as lifecycle
from memu.hosts import instruction
from memu.hosts.cursor import memorize_hook
from memu.hosts.cursor.prompt_hook import prompt_hook, recall_settings
from memu.hosts.cursor.sessions import SESSION_DIR
from memu.hosts.hooks.admission import workspace_lock

HOOK_EVENTS = {
    "beforeSubmitPrompt": "prompt-hook",
    "stop": "memorize-hook",
}
_PS_TOKEN_RE = re.compile(r"""'((?:[^']|'')*)'|"([^"]*)"|([^\s'"]+)""")


def _atomic_write(path: Path, data: bytes) -> None:
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.replace(name, path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _format_command(argv: list[str], *, windows: bool | None = None) -> str:
    is_win = sys.platform == "win32" if windows is None else windows
    if is_win:
        return "& " + " ".join(_ps_quote(part) for part in argv)
    return shlex.join(argv)


def _tokenize_command(command: str) -> list[str] | None:
    stripped = command.strip()
    if stripped.startswith("&"):
        rest = stripped[1:].lstrip()
        tokens: list[str] = []
        pos = 0
        while pos < len(rest):
            while pos < len(rest) and rest[pos].isspace():
                pos += 1
            if pos >= len(rest):
                break
            match = _PS_TOKEN_RE.match(rest, pos)
            if match is None:
                return None
            if match.group(1) is not None:
                tokens.append(match.group(1).replace("''", "'"))
            elif match.group(2) is not None:
                tokens.append(match.group(2))
            else:
                tokens.append(match.group(3))
            pos = match.end()
        return tokens
    try:
        return shlex.split(command, posix=True)
    except ValueError:
        return None


def home() -> Path:
    override = os.environ.get("CURSOR_HOME", "").strip()
    return Path(override).expanduser() if override else Path.home() / ".cursor"


def read() -> tuple[Path, bytes | None, dict[str, Any]]:
    path = home() / "hooks.json"
    if path.is_symlink():
        raise ValueError("Cursor hooks.json is a symlink; inspect its ownership before installation")  # noqa: TRY003
    original = path.read_bytes() if path.exists() else None
    data = json.loads(original.decode("utf-8-sig")) if original is not None else {}
    if not isinstance(data, dict) or not isinstance(data.get("hooks", {}), dict):
        raise TypeError("Cursor hooks.json must be an object with a hooks object")  # noqa: TRY003
    for entries in data.get("hooks", {}).values():
        if not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries):
            raise ValueError("Invalid Cursor hook entries; hooks.json was not changed")  # noqa: TRY003
    return path, original, data


def owns(entry: dict[str, Any], subcommand: str) -> bool:
    command = entry.get("command")
    if not isinstance(command, str):
        return False
    words = _tokenize_command(command)
    if not words or len(words) < 2:
        return False
    binary = words[0].replace("\\", "/").rsplit("/", 1)[-1].casefold()
    if binary in {"memu-cursor", "memu-cursor.exe"}:
        args = words[1:]
    else:
        offset = 2 if words[1:2] == ["-I"] else 1
        if words[offset : offset + 2] != ["-m", "memu.hosts.cursor.cli"]:
            return False
        args = words[offset + 2 :]
    if not args or args[0] != subcommand:
        return False
    rest = args[1:]
    while rest:
        if len(rest) < 2 or rest[0] not in {"--base-dir", "--session-dir"} or not isinstance(rest[1], str):
            return False
        rest = rest[2:]
    return True


def definitions(base: Path) -> dict[str, dict[str, str]]:
    python = str(Path(sys.executable)).replace("\\", "/")
    resolved_base = str(base.expanduser().resolve()).replace("\\", "/")
    resolved_sessions = str(Path(SESSION_DIR).expanduser().resolve()).replace("\\", "/")
    return {
        "beforeSubmitPrompt": {
            "command": _format_command([
                python,
                "-I",
                "-m",
                "memu.hosts.cursor.cli",
                "prompt-hook",
                "--base-dir",
                resolved_base,
            ]),
        },
        "stop": {
            "command": _format_command([
                python,
                "-I",
                "-m",
                "memu.hosts.cursor.cli",
                "memorize-hook",
                "--base-dir",
                resolved_base,
                "--session-dir",
                resolved_sessions,
            ]),
        },
    }


def _write(path: Path, original: bytes | None, data: dict[str, Any]) -> None:
    content = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if content == original:
        return
    current = path.read_bytes() if path.exists() else None
    if current != original:
        raise RuntimeError("Cursor hooks.json changed during installation; rerun instead of overwriting")  # noqa: TRY003
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = path.with_name("hooks.json.memu-backup")
    if backup.is_symlink():
        raise ValueError("Cursor hooks backup is a symlink; inspect ownership before updating")  # noqa: TRY003
    if original is not None and not backup.exists():
        backup.write_bytes(original)
    _atomic_write(path, content)
    if path.read_bytes() != content:
        raise RuntimeError("Cursor hooks.json read-back failed")  # noqa: TRY003


def install_hooks(base: Path) -> Path:
    path, original, data = read()
    data.setdefault("version", 1)
    hooks = data.setdefault("hooks", {})
    for event_name, entry in definitions(base).items():
        subcommand = HOOK_EVENTS[event_name]
        entries = hooks.setdefault(event_name, [])
        entries[:] = [item for item in entries if not owns(item, subcommand)]
        entries.append(entry)
    _write(path, original, data)
    return path


def remove_hooks() -> int:
    path, original, data = read()
    hooks = data.get("hooks", {})
    count = 0
    for event_name in list(hooks):
        entries = hooks[event_name]
        kept = [item for item in entries if not any(owns(item, sub) for sub in HOOK_EVENTS.values())]
        removed = len(entries) - len(kept)
        if removed:
            count += removed
            if kept:
                hooks[event_name] = kept
            else:
                del hooks[event_name]
    if count:
        _write(path, original, data)
    return count


async def _install_hooks_cmd(args: argparse.Namespace) -> int:
    path = install_hooks(Path(args.base_dir))
    print(f"Installed Cursor hooks in {path}")
    return 0


async def _remove_hooks_cmd(args: argparse.Namespace) -> int:
    removed = remove_hooks()
    print(f"Removed {removed} memU Cursor hook(s)")
    return 0


async def _command(argv: list[str]) -> int:
    from memu.hosts.cursor.cli import SPEC
    from memu.hosts.host_cli import build_parser

    args = build_parser(SPEC).parse_args(argv)
    return int(await args.handler(args))


async def _install_stage(stage: int, args: argparse.Namespace) -> None:
    if stage == 1:
        read()
        executable = shutil.which("cursor-agent")
        if not executable:
            print("   note: cursor-agent not on PATH (required for background memorization)")
    elif stage == 2:
        await lifecycle.backend(args, _command)
    else:
        lock = home() / ".memu-hooks-lock"
        lock.mkdir(parents=True, exist_ok=True)
        with workspace_lock(lock) as acquired:
            if not acquired:
                raise lifecycle.Blocked("Another Cursor hook installation is running; retry later.")  # noqa: TRY003
            install_hooks(Path(args.base_dir))


async def _install(args: argparse.Namespace) -> int:
    return await lifecycle.run(
        args,
        host="cursor",
        stages=("检查安装条件", "准备 memU 与记忆后端", "配置 Cursor hooks"),
        execute=_install_stage,
        welcome="\nWelcome to memU · Cursor",
        completion={
            "hook_verification": "cursor_hooks_json_readback",
            "hooks_path": str(home() / "hooks.json"),
            "notice": "Start a new Cursor session to load memU hooks.",
        },
    )


async def _uninstall(args: argparse.Namespace) -> int:
    lock = home() / ".memu-hooks-lock"
    lock.mkdir(parents=True, exist_ok=True)
    with workspace_lock(lock) as acquired:
        if not acquired:
            print("Another Cursor hook update is running", file=sys.stderr)
            return 2
        removed = remove_hooks()
        cleaned = instruction.cleanup([Path(args.path)], "memu-cursor") if getattr(args, "path", None) else []
    notice = "Start a new Cursor session to unload memU hooks."
    if getattr(args, "json", False):
        print(
            json.dumps({"status": "passed", "removed": removed, "instructions_removed": len(cleaned), "notice": notice})
        )
    else:
        print(f"Removed {removed} memU Cursor hook(s). {notice}")
    return 0


def register(sub: Any) -> None:
    install_cmd = sub.add_parser("install", help="Configure the backend and Cursor hooks")
    lifecycle.add_arguments(install_cmd, "cursor", install_missing=False)
    install_cmd.set_defaults(handler=_install)

    uninstall_cmd = sub.add_parser("uninstall", help="Remove memU Cursor hooks; preserve memory")
    uninstall_cmd.add_argument("--path", help="Optional project AGENTS.md to unpatch")
    uninstall_cmd.add_argument("--json", action="store_true")
    uninstall_cmd.set_defaults(handler=_uninstall)

    memorize_hook.register(sub)
    for name, handler, help_text in (
        ("recall-settings", recall_settings, "Resolve Cursor recall timing from shared configuration"),
        ("install-hook", _install_hooks_cmd, "Register memU hooks in ~/.cursor/hooks.json"),
        ("remove-hook", _remove_hooks_cmd, "Remove memU hooks from ~/.cursor/hooks.json"),
        ("prompt-hook", prompt_hook, "Retrieve context for a Cursor beforeSubmitPrompt event on stdin"),
    ):
        parser = sub.add_parser(name, help=help_text)
        parser.add_argument("--base-dir", default="~/.memu/hosts/cursor")
        parser.set_defaults(handler=handler)
