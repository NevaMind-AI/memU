"""Install and remove memU's OpenClaw plugin (before_prompt_build + agent_end); preserve user config."""

# ruff: noqa: TRY003, RUF001
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from importlib.resources import files
from pathlib import Path
from typing import Any

from memu.hosts import installation as lifecycle
from memu.hosts import instruction
from memu.hosts.hooks.admission import workspace_lock
from memu.hosts.install_language import text
from memu.hosts.openclaw import memorize_hook
from memu.hosts.openclaw.prompt_hook import prompt_hook, recall_settings
from memu.hosts.openclaw.sessions import SESSION_DIR

PLUGIN_ID = "memu"
PLUGIN_MARKER = "// memU managed OpenClaw plugin."
LEGACY_HANDLER_MARKER = "// memU managed OpenClaw hook."
LEGACY_HOOK_MD_MARKER = "name: memu"


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
        os.replace(name, path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


def openclaw_home() -> Path:
    override = os.environ.get("OPENCLAW_STATE_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    for candidate in ("~/.openclaw", "~/.clawdbot"):
        path = Path(candidate).expanduser()
        if path.exists():
            return path
    return Path("~/.openclaw").expanduser()


def target() -> Path:
    root = openclaw_home() / "extensions"
    path = root / PLUGIN_ID
    if root.is_symlink() or path.is_symlink():
        raise ValueError("Refusing to modify a linked OpenClaw plugin location")
    if path.exists():
        if not path.is_dir():
            raise ValueError("OpenClaw plugin location is not a directory")
        index_js = path / "index.js"
        manifest = path / "openclaw.plugin.json"
        if index_js.is_symlink() or (
            index_js.exists() and not index_js.read_text(encoding="utf-8").startswith(PLUGIN_MARKER)
        ):
            raise ValueError("Refusing to overwrite an unowned OpenClaw index.js")
        if manifest.is_symlink():
            raise ValueError("Refusing to overwrite a linked OpenClaw openclaw.plugin.json")
        if manifest.exists():
            try:
                parsed = json.loads(manifest.read_text(encoding="utf-8"))
            except ValueError:
                parsed = None
            if not isinstance(parsed, dict) or parsed.get("id") != PLUGIN_ID:
                raise ValueError("Refusing to overwrite an unowned OpenClaw openclaw.plugin.json")
    return path


def _regular_file(path: Path) -> bool:
    return not path.is_symlink() and path.is_file()


def _has_marker(entry: Path, marker: str) -> bool:
    if not _regular_file(entry):
        return False
    with entry.open("rb") as stream:
        return stream.readline().rstrip(b"\r\n") == marker.encode("utf-8")


def _legacy_internal_hook_files(path: Path) -> list[Path]:
    if path.parent.is_symlink() or path.is_symlink() or not path.is_dir():
        return []
    handler = path / "handler.js"
    manifest = path / "HOOK.md"
    if not _has_marker(handler, LEGACY_HANDLER_MARKER) and not (
        _regular_file(manifest)
        and manifest.read_text(encoding="utf-8", errors="replace").splitlines() == ["---", LEGACY_HOOK_MD_MARKER, "---"]
    ):
        return []
    return [entry for entry in (handler, manifest) if _regular_file(entry)]


def _owned_plugin_files(path: Path) -> list[Path]:
    if path.parent.is_symlink() or path.is_symlink() or not path.is_dir():
        return []
    index = path / "index.js"
    manifest = path / "openclaw.plugin.json"
    if not _has_marker(index, PLUGIN_MARKER) or not _regular_file(manifest):
        return []
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except ValueError:
        return []
    if not isinstance(data, dict) or data.get("id") != PLUGIN_ID:
        return []
    package = path / "package.json"
    return [index, manifest, package] if _regular_file(package) else [index, manifest]


def plugin_index_content(base: Path, session_dir: Path | None = None) -> str:
    template = files("memu.hosts.openclaw").joinpath("index.js").read_text(encoding="utf-8")
    resolved_base = str(base.expanduser().resolve()).replace("\\", "/")
    resolved_sessions = str((session_dir or (openclaw_home() / "agents")).expanduser().resolve()).replace("\\", "/")
    python = str(Path(sys.executable)).replace("\\", "/")
    return (
        template.replace("__MEMU_PYTHON__", json.dumps(python))
        .replace("__MEMU_BASE_DIR__", json.dumps(resolved_base))
        .replace("__MEMU_SESSION_DIR__", json.dumps(resolved_sessions))
    )


def plugin_manifest_content() -> str:
    return files("memu.hosts.openclaw").joinpath("openclaw.plugin.json").read_text(encoding="utf-8")


def plugin_package_content() -> str:
    return files("memu.hosts.openclaw").joinpath("package.json").read_text(encoding="utf-8")


def _plugin_enabled_in_json(data: dict[str, Any]) -> bool:
    plugins = data.get("plugins")
    if not isinstance(plugins, dict) or plugins.get("enabled") is False:
        return False
    deny = plugins.get("deny")
    if isinstance(deny, list) and PLUGIN_ID in deny:
        return False
    allow = plugins.get("allow")
    if isinstance(allow, list) and allow and PLUGIN_ID not in allow:
        return False
    entries = plugins.get("entries")
    entry = entries.get(PLUGIN_ID) if isinstance(entries, dict) else None
    return isinstance(entry, dict) and entry.get("enabled") is True


def _clear_legacy_internal_entry(data: dict[str, Any]) -> None:
    hooks = data.get("hooks")
    internal = hooks.get("internal") if isinstance(hooks, dict) else None
    internal_entries = internal.get("entries") if isinstance(internal, dict) else None
    if isinstance(internal_entries, dict):
        internal_entries.pop(PLUGIN_ID, None)


def _set_plugin_enabled_in_data(data: dict[str, Any], *, enabled: bool) -> bool:
    if enabled:
        plugins = data.setdefault("plugins", {})
        if not isinstance(plugins, dict):
            return False
        deny = plugins.get("deny")
        if isinstance(deny, list) and PLUGIN_ID in deny:
            return False
        plugins["enabled"] = True
        allow = plugins.get("allow")
        if isinstance(allow, list) and PLUGIN_ID not in allow:
            allow.append(PLUGIN_ID)
        entries = plugins.setdefault("entries", {})
        entry = entries.setdefault(PLUGIN_ID, {}) if isinstance(entries, dict) else None
        if not isinstance(entry, dict):
            return False
        entry["enabled"] = True
        return True

    plugins = data.get("plugins")
    if isinstance(plugins, dict):
        entries = plugins.get("entries")
        if isinstance(entries, dict):
            entries.pop(PLUGIN_ID, None)
        allow = plugins.get("allow")
        if isinstance(allow, list):
            plugins["allow"] = [item for item in allow if item != PLUGIN_ID]
    return True


def _update_openclaw_json(config_path: Path, *, enabled: bool, plugin: bool, clear_legacy: bool) -> bool:
    try:
        data = json.loads(config_path.read_text(encoding="utf-8-sig")) if config_path.exists() else {}
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict) or (plugin and not _set_plugin_enabled_in_data(data, enabled=enabled)):
        return False
    legacy = openclaw_home() / "hooks" / PLUGIN_ID
    if clear_legacy or (enabled and not legacy.exists() and not legacy.is_symlink()):
        _clear_legacy_internal_entry(data)
    _atomic_write_text(config_path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return True


class _ConfigBlocked(ValueError):
    """OpenClaw configuration cannot be updated safely."""


def _toggle_openclaw_config(*, enabled: bool, plugin: bool = True, clear_legacy: bool = False) -> bool:
    cli_enabled = False
    executable = shutil.which("openclaw") if plugin else None
    if executable:
        action = "enable" if enabled else "disable"
        kwargs: dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "timeout": 30,
            "check": False,
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        result = subprocess.run([executable, "plugins", action, PLUGIN_ID], **kwargs)  # noqa: S603
        cli_enabled = result.returncode == 0

    config_path = openclaw_home() / "openclaw.json"
    if config_path.is_symlink():
        raise _ConfigBlocked("OpenClaw openclaw.json is a symlink; inspect ownership before updating")
    if not config_path.exists() and not enabled:
        return True
    # The plugins command does not disable a legacy internal hook.
    if cli_enabled and config_path.exists() and not clear_legacy:
        try:
            existing = json.loads(config_path.read_text(encoding="utf-8-sig"))
        except ValueError:
            # OpenClaw allows JSON5; trust successful CLI enablement rather than rewriting JSON5.
            return True
        if isinstance(existing, dict) and (
            _plugin_enabled_in_json(existing)
            if enabled
            else (
                isinstance(existing.get("plugins"), dict)
                and isinstance(existing["plugins"].get("entries"), dict)
                and PLUGIN_ID not in existing["plugins"]["entries"]
            )
            or not isinstance(existing.get("plugins"), dict)
        ):
            return True
    return _update_openclaw_json(config_path, enabled=enabled, plugin=plugin, clear_legacy=clear_legacy) or (
        cli_enabled and not clear_legacy
    )


def _remove_owned_files(entries: list[Path]) -> None:
    if not entries:
        return
    for entry in entries:
        entry.unlink()
    directory = entries[0].parent
    if not any(directory.iterdir()):
        directory.rmdir()


def install_hook(base: Path, session_dir: Path | None = None) -> Path:
    destination = target()
    legacy_files = _legacy_internal_hook_files(openclaw_home() / "hooks" / PLUGIN_ID)
    destination.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(destination / "openclaw.plugin.json", plugin_manifest_content())
    _atomic_write_text(destination / "package.json", plugin_package_content())
    _atomic_write_text(destination / "index.js", plugin_index_content(base, session_dir))
    if not _toggle_openclaw_config(enabled=True, clear_legacy=bool(legacy_files)):
        raise ValueError("Failed to enable memU plugin in OpenClaw configuration")
    _remove_owned_files(legacy_files)
    return destination


def _disable_hooks(*, plugin: bool, legacy: bool) -> None:
    try:
        disabled = _toggle_openclaw_config(enabled=False, plugin=plugin, clear_legacy=legacy)
    except (OSError, subprocess.SubprocessError) as exc:
        raise _ConfigBlocked(f"Could not disable memU in openclaw.json: {exc}") from exc
    if not disabled:
        raise _ConfigBlocked("Could not disable memU in openclaw.json. Check the configuration and retry.")


def remove_hook(*, retained: list[str] | None = None) -> int:
    """Count removed plugins/hooks, including those whose directory still contains user files."""
    home = openclaw_home()
    plugin_files = _owned_plugin_files(home / "extensions" / PLUGIN_ID)
    legacy_files = _legacy_internal_hook_files(home / "hooks" / PLUGIN_ID)
    owned = [entries for entries in (plugin_files, legacy_files) if entries]
    if not owned:
        return 0
    try:
        _disable_hooks(plugin=bool(plugin_files), legacy=bool(legacy_files))
        for entries in owned:
            _remove_owned_files(entries)
    finally:
        if retained is not None:
            for entries in owned:
                directory = entries[0].parent
                if directory.exists():
                    retained.append(str(directory))
    return len(owned)


def _report_retained(retained: list[str]) -> None:
    if retained:
        print(f"Retained directories with other files: {', '.join(retained)}")


async def _install_hook_cmd(args: argparse.Namespace) -> int:
    session_dir = Path(args.session_dir).expanduser() if getattr(args, "session_dir", None) else None
    path = install_hook(Path(args.base_dir), session_dir)
    print(f"Installed OpenClaw plugin in {path}")
    return 0


async def _remove_hook_cmd(_args: argparse.Namespace) -> int:
    retained: list[str] = []
    try:
        removed = remove_hook(retained=retained)
    except _ConfigBlocked as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"Removed {removed} memU OpenClaw plugin/hook(s)")
    _report_retained(retained)
    return 0


async def _command(argv: list[str]) -> int:
    from memu.hosts.host_cli import build_parser
    from memu.hosts.openclaw.cli import SPEC

    args = build_parser(SPEC).parse_args(argv)
    return int(await args.handler(args))


def _check_config_and_target() -> None:
    try:
        target()
    except ValueError:
        raise lifecycle.Blocked("OpenClaw 插件安装位置已有非 memU 文件或链接，请检查归属后重试。") from None

    config_path = openclaw_home() / "openclaw.json"
    if config_path.is_symlink():
        raise lifecycle.Blocked("openclaw.json 配置无效、为符号链接或显式禁用了 memu，请检查后重试。")
    if config_path.exists():
        try:
            data = json.loads(config_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            data = None
        if isinstance(data, dict):
            deny = data.get("plugins", {}).get("deny") if isinstance(data.get("plugins"), dict) else None
            if isinstance(deny, list) and PLUGIN_ID in deny:
                raise lifecycle.Blocked("openclaw.json 配置无效、为符号链接或显式禁用了 memu，请检查后重试。")

    home = openclaw_home()
    try:
        instruction.check_skill_cleanup(home / "skills", "memu-openclaw")
    except ValueError as exc:
        raise lifecycle.Blocked(str(exc)) from exc
    lifecycle.check_cleanup(home / "workspace", "memu-openclaw", "AGENTS.md")


def _verify_agent(executable: str) -> None:
    kwargs: dict[str, Any] = {"capture_output": True, "text": True, "timeout": 10, "check": False}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run([executable, "--version"], **kwargs)  # noqa: S603
    except (OSError, subprocess.SubprocessError):
        raise lifecycle.Blocked("OpenClaw CLI 启动检查失败，openclaw --version 未通过；请检查程序是否完整。") from None
    output = (result.stdout or "") + (result.stderr or "")
    if result.returncode != 0 or not output.strip():
        raise lifecycle.Blocked("OpenClaw CLI 启动检查失败，openclaw --version 未通过；请检查程序是否完整。")


def _verify_installed_plugin(base: Path) -> None:
    destination = target()
    checks = (
        (destination / "openclaw.plugin.json", plugin_manifest_content()),
        (destination / "package.json", plugin_package_content()),
        (destination / "index.js", plugin_index_content(base)),
    )
    for file_path, expected in checks:
        if not file_path.is_file() or file_path.read_text(encoding="utf-8") != expected:
            raise lifecycle.Failed(text("OpenClaw 插件回读验证失败，请重新运行安装。"))

    config_path = openclaw_home() / "openclaw.json"
    if not config_path.is_file():
        raise lifecycle.Failed(text("OpenClaw 插件回读验证失败，请重新运行安装。"))
    try:
        data = json.loads(config_path.read_text(encoding="utf-8-sig"))
    except ValueError:
        return
    if not isinstance(data, dict) or not _plugin_enabled_in_json(data):
        raise lifecycle.Failed(text("OpenClaw 插件回读验证失败，请重新运行安装。"))


async def _install_stage(stage: int, args: argparse.Namespace) -> None:
    home = openclaw_home()
    if stage == 1:
        executable = shutil.which("openclaw")
        if not executable:
            raise lifecycle.Blocked("未在 PATH 中找到 openclaw；请在可运行 openclaw 的终端中重新安装 memU。")
        _verify_agent(executable)
        _check_config_and_target()
        print(text("   OpenClaw CLI：{path}", path=executable))
    elif stage == 2:
        await lifecycle.backend(args, _command)
    else:
        lock = home / ".memu-hooks-lock"
        lock.mkdir(parents=True, exist_ok=True)
        with workspace_lock(lock) as acquired:
            if not acquired:
                raise lifecycle.Blocked("另一个 OpenClaw 插件安装正在运行，请稍后重试。")
            _check_config_and_target()
            install_hook(Path(args.base_dir))
            instruction.cleanup([home / "workspace" / "AGENTS.md"], "memu-openclaw", skills_dir=home / "skills")
            _verify_installed_plugin(Path(args.base_dir))


async def _install(args: argparse.Namespace) -> int:
    return await lifecycle.run(
        args,
        host="openclaw",
        stages=("检查安装条件", "准备 memU 与记忆后端", "配置并检查 OpenClaw 插件"),
        execute=_install_stage,
        welcome="\n👋  欢迎安装 memU · OpenClaw",
        completion={
            "hook_verification": "openclaw_plugin_readback",
            "hooks_path": str(openclaw_home() / "extensions" / PLUGIN_ID),
            "restart_required": True,
            "notice": "请重启 OpenClaw 网关（`openclaw gateway restart`）或新开会话以加载 memU 插件。",
        },
    )


def _uninstall_failure(args: argparse.Namespace, error: Exception, removed: int, retained: list[str]) -> int:
    if getattr(args, "json", False):
        print(json.dumps({"status": "failed", "error": str(error), "removed": removed, "retained": retained}))
    else:
        print(str(error), file=sys.stderr)
    return 1


async def _uninstall(args: argparse.Namespace) -> int:
    home = openclaw_home()
    lock = home / ".memu-hooks-lock"
    lock.mkdir(parents=True, exist_ok=True)
    with workspace_lock(lock) as acquired:
        if not acquired:
            print("Another OpenClaw plugin update is running", file=sys.stderr)
            return 2
        retained: list[str] = []
        try:
            instruction.check_skill_cleanup(home / "skills", "memu-openclaw")
        except ValueError as exc:
            return _uninstall_failure(args, exc, 0, retained)
        try:
            removed = remove_hook(retained=retained)
        except _ConfigBlocked as exc:
            return _uninstall_failure(args, exc, 0, retained)
        try:
            cleaned = instruction.cleanup(
                [home / "workspace" / "AGENTS.md"],
                "memu-openclaw",
                skills_dir=home / "skills",
            )
        except ValueError as exc:
            return _uninstall_failure(args, exc, removed, retained)
    notice = "Restart the OpenClaw gateway (`openclaw gateway restart`) to unload the memU plugin."
    if getattr(args, "json", False):
        print(
            json.dumps({
                "status": "passed",
                "removed": removed,
                "retained": retained,
                "retrieval_artifacts_removed": len(cleaned),
                "notice": notice,
            })
        )
    else:
        print(f"Removed {removed} memU OpenClaw plugin/hook(s) and {len(cleaned)} retrieval artifact(s). {notice}")
        _report_retained(retained)
    return 0


def register(sub: Any) -> None:
    install_cmd = sub.add_parser("install", help="Configure the backend and OpenClaw memory plugin")
    lifecycle.add_arguments(install_cmd, "openclaw", install_missing=False)
    install_cmd.set_defaults(handler=_install)

    uninstall_cmd = sub.add_parser(
        "uninstall", help="Remove memU OpenClaw plugin and legacy instructions; preserve memory"
    )
    uninstall_cmd.add_argument("--json", action="store_true")
    uninstall_cmd.set_defaults(handler=_uninstall)

    memorize_hook.register(sub)
    for name, handler, help_text in (
        ("recall-settings", recall_settings, "Resolve OpenClaw recall timing from shared configuration"),
        ("install-hook", _install_hook_cmd, "Install memU plugin under ~/.openclaw/extensions/memu"),
        ("remove-hook", _remove_hook_cmd, "Remove memU plugin under ~/.openclaw/extensions/memu"),
        ("prompt-hook", prompt_hook, "Retrieve context for an OpenClaw before_prompt_build event on stdin"),
    ):
        parser = sub.add_parser(name, help=help_text)
        parser.add_argument("--base-dir", default="~/.memu/hosts/openclaw")
        if name == "install-hook":
            parser.add_argument("--session-dir", default=SESSION_DIR)
        parser.set_defaults(handler=handler)
