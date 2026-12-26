"""Environment-based configuration for the community bot."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

# community/discord-bot/memu_discord_bot/config.py -> repository root
REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DOCS = (str(REPO_ROOT / "README.md"), str(REPO_ROOT / "docs" / "site"))
DEFAULT_MODEL = "MaaS_Deepseek_V4_flash_20260731"
REPLY_MODES = ("question", "mention", "all")


class ConfigError(ValueError):
    """Raised when a required setting is missing or invalid."""

    def __init__(self, setting: str, problem: str) -> None:
        super().__init__(f"{setting}: {problem}")


def _first(env: Mapping[str, str], *names: str) -> str:
    for name in names:
        value = env.get(name, "").strip()
        if value:
            return value
    return ""


def _parse_ids(raw: str) -> frozenset[int]:
    ids: set[int] = set()
    for part in raw.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if not part.isdigit():
            raise ConfigError("BOT_CHANNEL_IDS", f"non-numeric id {part!r}")
        ids.add(int(part))
    return frozenset(ids)


@dataclass(frozen=True)
class BotConfig:
    discord_token: str
    llm_api_key: str
    llm_base_url: str
    llm_model: str
    channel_ids: frozenset[int]
    docs_paths: tuple[str, ...]
    reply_mode: str = "question"
    cooldown_seconds: float = 20.0
    max_context_chars: int = 6000

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None, *, require_discord: bool = True) -> BotConfig:
        env = os.environ if env is None else env
        token = _first(env, "DISCORD_BOT_TOKEN")
        api_key = _first(env, "LLM_API_KEY", "NEVATOKEN_API_KEY", "OPENAI_API_KEY")
        base_url = _first(env, "LLM_BASE_URL", "OPENAI_BASE_URL")
        channel_ids = _parse_ids(_first(env, "BOT_CHANNEL_IDS"))

        missing = []
        if require_discord and not token:
            missing.append("DISCORD_BOT_TOKEN")
        if require_discord and not channel_ids:
            missing.append("BOT_CHANNEL_IDS")
        if not api_key:
            missing.append("LLM_API_KEY")
        if not base_url:
            missing.append("LLM_BASE_URL")
        if missing:
            raise ConfigError(", ".join(missing), "missing")

        reply_mode = _first(env, "BOT_REPLY_MODE") or "question"
        if reply_mode not in REPLY_MODES:
            raise ConfigError("BOT_REPLY_MODE", f"must be one of {REPLY_MODES}, got {reply_mode!r}")

        docs_raw = _first(env, "BOT_DOCS")
        docs = tuple(p.strip() for p in docs_raw.split(",") if p.strip()) if docs_raw else DEFAULT_DOCS

        return cls(
            discord_token=token,
            llm_api_key=api_key,
            llm_base_url=base_url,
            llm_model=_first(env, "LLM_MODEL") or DEFAULT_MODEL,
            channel_ids=channel_ids,
            docs_paths=docs,
            reply_mode=reply_mode,
            cooldown_seconds=float(_first(env, "BOT_COOLDOWN_SECONDS") or 20),
            max_context_chars=int(_first(env, "BOT_MAX_CONTEXT_CHARS") or 6000),
        )
