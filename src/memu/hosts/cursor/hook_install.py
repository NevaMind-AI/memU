"""Manage memU hooks in Cursor's hooks.json; preserve unrelated hooks."""

# ruff: noqa: TRY003, RUF001
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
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
from memu.hosts.install_language import text

HOOK_EVENTS = {
    "beforeSubmitPrompt": "prompt-hook",
    "afterAgentResponse": "memorize-hook",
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
        raise ValueError("Cursor hooks.json is a symlink; inspect its ownership before installation")
    original = path.read_bytes() if path.exists() else None
    data = json.loads(original.decode("utf-8-sig")) if original is not None else {}
    if not isinstance(data, dict) or not isinstance(data.get("hooks", {}), dict):
        raise TypeError("Cursor hooks.json must be an object with a hooks object")
    for entries in data.get("hooks", {}).values():
        if not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries):
            raise ValueError("Invalid Cursor hook entries; hooks.json was not changed")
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
    memorize = _format_command([
        python,
        "-I",
        "-m",
        "memu.hosts.cursor.cli",
        "memorize-hook",
        "--base-dir",
        resolved_base,
        "--session-dir",
        resolved_sessions,
    ])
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
        "afterAgentResponse": {"command": memorize},
        "stop": {"command": memorize},
    }


def _write(path: Path, original: bytes | None, data: dict[str, Any]) -> None:
    content = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if content == original:
        return
    current = path.read_bytes() if path.exists() else None
    if current != original:
        raise RuntimeError("Cursor hooks.json changed during installation; rerun instead of overwriting")
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = path.with_name("hooks.json.memu-backup")
    if backup.is_symlink():
        raise ValueError("Cursor hooks backup is a symlink; inspect ownership before updating")
    if original is not None and not backup.exists():
        backup.write_bytes(original)
    _atomic_write(path, content)
    if path.read_bytes() != content:
        raise RuntimeError("Cursor hooks.json read-back failed")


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


def _check_hooks_file() -> None:
    try:
        read()
    except (ValueError, TypeError, json.JSONDecodeError):
        raise lifecycle.Blocked("Cursor hooks 配置无效或为符号链接，请先检查归属后重试。") from None


def _verify_agent(executable: str) -> None:
    kwargs: dict[str, Any] = {"capture_output": True, "text": True, "timeout": 10, "check": False}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run([executable, "--version"], **kwargs)  # noqa: S603
    except (OSError, subprocess.SubprocessError):
        raise lifecycle.Blocked(
            "Cursor CLI 启动检查失败，cursor-agent --version 未通过；请检查程序是否完整。"
        ) from None
    output = (result.stdout or "") + (result.stderr or "")
    if result.returncode != 0 or not output.strip():
        raise lifecycle.Blocked("Cursor CLI 启动检查失败，cursor-agent --version 未通过；请检查程序是否完整。")


def _verify_installed_hooks(base: Path) -> None:
    _, _, data = read()
    hooks_map = data.get("hooks", {})
    for event_name, expected in definitions(base).items():
        subcommand = HOOK_EVENTS[event_name]
        matches = [item for item in hooks_map.get(event_name, []) if owns(item, subcommand)]
        if len(matches) != 1 or matches[0] != expected:
            raise lifecycle.Failed(text("Cursor hooks 回读验证失败，请重新运行安装。"))


async def _install_stage(stage: int, args: argparse.Namespace) -> None:
    if stage == 1:
        from memu.hosts.cursor.cli import SPEC

        executable = shutil.which("cursor-agent")
        if not executable:
            raise lifecycle.Blocked(
                text(
                    "未在 PATH 中找到 cursor-agent；请先安装 Cursor Agent CLI 并在可运行的终端中重新安装 memU。\n{hint}",
                    hint=SPEC.install_hint,
                )
            )
        _verify_agent(executable)
        _check_hooks_file()
        print(text("   Cursor CLI：{path}", path=executable))
    elif stage == 2:
        await lifecycle.backend(args, _command)
    else:
        lock = home() / ".memu-hooks-lock"
        lock.mkdir(parents=True, exist_ok=True)
        with workspace_lock(lock) as acquired:
            if not acquired:
                raise lifecycle.Blocked("另一个 Cursor hook 安装正在运行，请稍后重试。")
            _check_hooks_file()
            install_hooks(Path(args.base_dir))
            _verify_installed_hooks(Path(args.base_dir))


async def _install(args: argparse.Namespace) -> int:
    return await lifecycle.run(
        args,
        host="cursor",
        stages=("检查安装条件", "准备 memU 与记忆后端", "配置并检查 Cursor hooks"),
        execute=_install_stage,
        welcome="\n👋  欢迎安装 memU · Cursor",
        completion={
            "hook_verification": "cursor_hooks_json_readback",
            "hooks_path": str(home() / "hooks.json"),
            "notice": "请新开 Cursor 会话以加载 memU hooks。后台记忆需保持 Cursor IDE 已登录或运行过 `cursor-agent login`。",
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
