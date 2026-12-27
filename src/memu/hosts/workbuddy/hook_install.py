"""Manage memU hooks in WorkBuddy's settings.json; preserve unrelated hooks and config."""

# ruff: noqa: TRY003, RUF001
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from memu.hosts import installation as lifecycle
from memu.hosts import instruction
from memu.hosts.hooks.admission import workspace_lock
from memu.hosts.install_language import text
from memu.hosts.workbuddy import memorize_hook
from memu.hosts.workbuddy.prompt_hook import prompt_hook, recall_settings
from memu.hosts.workbuddy.sessions import SESSION_DIR

HOOK_EVENTS = {
    "UserPromptSubmit": "prompt-hook",
    "Stop": "memorize-hook",
}
_TOKEN_RE = re.compile(r'"([^"]*)"|\'([^\']*)\'|([^\s"\']+)')


def home() -> Path:
    for var in ("WORKBUDDY_HOME", "WORKBUDDY_CONFIG_DIR"):
        override = os.environ.get(var, "").strip()
        if override:
            return Path(override).expanduser()
    modern = Path.home() / ".workbuddy-ai"
    legacy = Path.home() / ".workbuddy"
    if modern.exists() and ((modern / "settings.json").exists() or not (legacy / "settings.json").exists()):
        return modern
    return legacy


def _legacy_instruction_paths() -> list[Path]:
    candidates = [
        Path("~/.workbuddy/SOUL.md").expanduser(),
        Path("~/.workbuddy/MEMORY.md").expanduser(),
        home() / "SOUL.md",
        home() / "MEMORY.md",
    ]
    seen: list[Path] = []
    for path in candidates:
        if path not in seen:
            seen.append(path)
    return seen


def _atomic_write(path: Path, data: bytes) -> None:
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.replace(name, path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


def _format_command(argv: list[str], *, windows: bool | None = None) -> str:
    is_win = sys.platform == "win32" if windows is None else windows
    return subprocess.list2cmdline(argv) if is_win else shlex.join(argv)


def _tokenize_command(command: str) -> list[str] | None:
    tokens: list[str] = []
    pos = 0
    length = len(command)
    while pos < length:
        while pos < length and command[pos].isspace():
            pos += 1
        if pos >= length:
            break
        match = _TOKEN_RE.match(command, pos)
        if match is None:
            return None
        token = match.group(1) if match.group(1) is not None else match.group(2)
        tokens.append(token if token is not None else match.group(3))
        pos = match.end()
    return tokens


def read() -> tuple[Path, bytes | None, dict[str, Any]]:
    path = home() / "settings.json"
    if path.is_symlink():
        raise ValueError("WorkBuddy settings.json is a symlink; inspect ownership before installation")
    original = path.read_bytes() if path.exists() else None
    data = json.loads(original.decode("utf-8-sig")) if original is not None else {}
    if not isinstance(data, dict) or not isinstance(data.get("hooks", {}), dict):
        raise TypeError("WorkBuddy settings must be an object with a hooks object")
    for groups in data.get("hooks", {}).values():
        if not isinstance(groups, list) or any(
            not isinstance(group, dict)
            or not isinstance(group.get("hooks"), list)
            or any(not isinstance(hook, dict) for hook in group["hooks"])
            for group in groups
        ):
            raise ValueError("Invalid WorkBuddy hook groups; settings were not changed")
    return path, original, data


def owns(hook: dict[str, Any], subcommand: str) -> bool:
    if hook.get("type") != "command" or not isinstance(hook.get("command"), str):
        return False
    raw_args = hook.get("args")
    if isinstance(raw_args, list):
        words = [hook["command"], *[str(item) for item in raw_args]]
    else:
        parsed = _tokenize_command(hook["command"])
        if parsed is None:
            return False
        words = parsed
    if len(words) < 2:
        return False
    binary = words[0].replace("\\", "/").rsplit("/", 1)[-1].casefold()
    if binary in {"memu-workbuddy", "memu-workbuddy.exe"}:
        args = words[1:]
    else:
        offset = 2 if words[1:2] == ["-I"] else 1
        if words[offset : offset + 2] != ["-m", "memu.hosts.workbuddy.cli"]:
            return False
        args = words[offset + 2 :]
    if not args or args[0] != subcommand:
        return False
    rest = args[1:]
    while rest:
        if len(rest) < 2 or rest[0] not in {"--base-dir", "--session-dir", "--agent"} or not isinstance(rest[1], str):
            return False
        rest = rest[2:]
    return True


def definitions(base: Path, *, agent: str | None = None) -> dict[str, dict[str, Any]]:
    python = str(Path(sys.executable)).replace("\\", "/")
    resolved_base = str(base.expanduser().resolve()).replace("\\", "/")
    resolved_sessions = str(Path(SESSION_DIR).expanduser().resolve()).replace("\\", "/")
    memorize_argv = [
        python,
        "-I",
        "-m",
        "memu.hosts.workbuddy.cli",
        "memorize-hook",
        "--base-dir",
        resolved_base,
        "--session-dir",
        resolved_sessions,
    ]
    if agent:
        memorize_argv.extend(["--agent", agent])
    return {
        "UserPromptSubmit": {
            "type": "command",
            "command": _format_command([
                python,
                "-I",
                "-m",
                "memu.hosts.workbuddy.cli",
                "prompt-hook",
                "--base-dir",
                resolved_base,
            ]),
            "timeout": 45,
        },
        "Stop": {
            "type": "command",
            "command": _format_command(memorize_argv),
            "timeout": 10,
        },
    }


def _write(path: Path, original: bytes | None, data: dict[str, Any]) -> None:
    content = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if content == original:
        return
    current = path.read_bytes() if path.exists() else None
    if current != original:
        raise RuntimeError("WorkBuddy settings changed during installation; rerun instead of overwriting")
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = path.with_name("settings.json.memu-backup")
    if backup.is_symlink():
        raise ValueError("WorkBuddy settings backup is a symlink; inspect ownership before updating")
    if original is not None and not backup.exists():
        backup.write_bytes(original)
    _atomic_write(path, content)
    if path.read_bytes() != content:
        raise RuntimeError("WorkBuddy settings read-back failed")


def install_hooks(base: Path, *, agent: str | None = None) -> Path:
    path, original, data = read()
    hooks = data.setdefault("hooks", {})
    for event_name, definition in definitions(base, agent=agent).items():
        subcommand = HOOK_EVENTS[event_name]
        groups = hooks.setdefault(event_name, [])
        matching = [(group, hook) for group in groups for hook in group["hooks"] if owns(hook, subcommand)]
        for group, hook in matching:
            group["hooks"].remove(hook)
            if not group["hooks"]:
                groups.remove(group)
        groups.append({"hooks": [definition]})
    _write(path, original, data)
    return path


def remove_hooks() -> int:
    path, original, data = read()
    hooks = data.get("hooks", {})
    count = 0
    for event_name in list(hooks):
        groups = hooks[event_name]
        for group in groups[:]:
            kept = [hook for hook in group["hooks"] if not any(owns(hook, sub) for sub in HOOK_EVENTS.values())]
            removed = len(group["hooks"]) - len(kept)
            count += removed
            if removed:
                group["hooks"] = kept
                if not kept:
                    groups.remove(group)
        if not groups:
            del hooks[event_name]
    if count:
        _write(path, original, data)
    return count


async def _install_hooks_cmd(args: argparse.Namespace) -> int:
    path = install_hooks(Path(args.base_dir), agent=getattr(args, "agent", None))
    print(f"Installed WorkBuddy hooks in {path}")
    return 0


async def _remove_hooks_cmd(_args: argparse.Namespace) -> int:
    removed = remove_hooks()
    print(f"Removed {removed} memU WorkBuddy hook(s)")
    return 0


async def _command(argv: list[str]) -> int:
    from memu.hosts.host_cli import build_parser
    from memu.hosts.workbuddy.cli import SPEC

    args = build_parser(SPEC).parse_args(argv)
    return int(await args.handler(args))


def _check_settings_and_cleanup() -> None:
    try:
        read()
    except (ValueError, TypeError, json.JSONDecodeError):
        raise lifecycle.Blocked("WorkBuddy settings.json 格式无效或为符号链接，请先检查归属后重试。") from None
    for candidate in _legacy_instruction_paths():
        if candidate.exists() or candidate.is_symlink():
            lifecycle.check_cleanup(candidate.parent, "memu-workbuddy", candidate.name)


def _verify_agent(executable: str) -> None:
    kwargs: dict[str, Any] = {"capture_output": True, "text": True, "timeout": 10, "check": False}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run([executable, "--version"], **kwargs)  # noqa: S603
    except (OSError, subprocess.SubprocessError):
        raise lifecycle.Blocked(
            "CodeBuddy CLI 启动检查失败，codebuddy --version 未通过；请检查程序是否完整。"
        ) from None
    output = (result.stdout or "") + (result.stderr or "")
    if result.returncode != 0 or not output.strip():
        raise lifecycle.Blocked("CodeBuddy CLI 启动检查失败，codebuddy --version 未通过；请检查程序是否完整。")


def _verify_installed_hooks(base: Path, *, agent: str | None = None) -> None:
    _, _, data = read()
    hooks_map = data.get("hooks", {})
    for event_name, expected in definitions(base, agent=agent).items():
        subcommand = HOOK_EVENTS[event_name]
        matches = [hook for group in hooks_map.get(event_name, []) for hook in group["hooks"] if owns(hook, subcommand)]
        if len(matches) != 1 or matches[0] != expected:
            raise lifecycle.Failed(text("WorkBuddy hooks 回读验证失败，请重新运行安装。"))


async def _install_stage(stage: int, args: argparse.Namespace) -> None:
    if stage == 1:
        from memu.hosts.workbuddy.cli import SPEC

        executable = memorize_hook.find_agent(getattr(args, "agent", None))
        if not executable:
            raise lifecycle.Blocked(
                text(
                    "未在 PATH 中找到 codebuddy；请先安装 CodeBuddy CLI 并在可运行的终端中重新安装，或使用 --agent PATH 指定程序。\n{hint}",
                    hint=f"{SPEC.install_hint}\n{SPEC.auth_hint}",
                )
            )
        _verify_agent(executable)
        _check_settings_and_cleanup()
        print(text("   CodeBuddy CLI：{path}", path=executable))
    elif stage == 2:
        await lifecycle.backend(args, _command)
    else:
        lock = home() / ".memu-hooks-lock"
        lock.mkdir(parents=True, exist_ok=True)
        with workspace_lock(lock) as acquired:
            if not acquired:
                raise lifecycle.Blocked("另一个 WorkBuddy hook 安装正在运行，请稍后重试。")
            _check_settings_and_cleanup()
            agent_override = getattr(args, "agent", None)
            install_hooks(Path(args.base_dir), agent=agent_override)
            instruction.cleanup(_legacy_instruction_paths(), "memu-workbuddy")
            _verify_installed_hooks(Path(args.base_dir), agent=agent_override)


async def _install(args: argparse.Namespace) -> int:
    return await lifecycle.run(
        args,
        host="workbuddy",
        stages=("检查安装条件", "准备 memU 与记忆后端", "配置并检查 WorkBuddy hooks"),
        execute=_install_stage,
        welcome="\n👋  欢迎安装 memU · WorkBuddy",
        completion={
            "hook_verification": "workbuddy_settings_json_readback",
            "hooks_path": str(home() / "settings.json"),
            "notice": "请重启 WorkBuddy 或新开会话以加载 memU hooks。如曾配置 WorkBuddy 定时任务，请自行删除。",
        },
    )


async def _uninstall(args: argparse.Namespace) -> int:
    lock = home() / ".memu-hooks-lock"
    lock.mkdir(parents=True, exist_ok=True)
    with workspace_lock(lock) as acquired:
        if not acquired:
            print("Another WorkBuddy hook update is running", file=sys.stderr)
            return 2
        for candidate in _legacy_instruction_paths():
            if candidate.exists() or candidate.is_symlink():
                lifecycle.check_cleanup(candidate.parent, "memu-workbuddy", candidate.name)
        removed = remove_hooks()
        cleaned = instruction.cleanup(_legacy_instruction_paths(), "memu-workbuddy")
    notice = "Restart WorkBuddy or start a new session to unload memU hooks."
    if getattr(args, "json", False):
        print(
            json.dumps({
                "status": "passed",
                "removed": removed,
                "instructions_removed": len(cleaned),
                "notice": notice,
            })
        )
    else:
        print(f"Removed {removed} memU WorkBuddy hook(s) and {len(cleaned)} legacy instruction(s). {notice}")
    return 0


def register(sub: Any) -> None:
    install_cmd = sub.add_parser("install", help="Configure the backend and WorkBuddy hooks")
    lifecycle.add_arguments(install_cmd, "workbuddy", install_missing=False)
    install_cmd.add_argument("--agent", default=None, help="Path to codebuddy (or compatible headless agent)")
    install_cmd.set_defaults(handler=_install)

    uninstall_cmd = sub.add_parser("uninstall", help="Remove memU WorkBuddy hooks; preserve memory")
    uninstall_cmd.add_argument("--json", action="store_true")
    uninstall_cmd.set_defaults(handler=_uninstall)

    memorize_hook.register(sub)
    for name, handler, help_text in (
        ("recall-settings", recall_settings, "Resolve WorkBuddy recall timing from shared configuration"),
        ("install-hook", _install_hooks_cmd, "Register memU hooks in WorkBuddy settings.json"),
        ("remove-hook", _remove_hooks_cmd, "Remove memU hooks from WorkBuddy settings.json"),
        ("prompt-hook", prompt_hook, "Retrieve context for a WorkBuddy UserPromptSubmit event on stdin"),
    ):
        parser = sub.add_parser(name, help=help_text)
        parser.add_argument("--base-dir", default="~/.memu/hosts/workbuddy")
        if name == "install-hook":
            parser.add_argument("--agent", default=None)
        parser.set_defaults(handler=handler)
