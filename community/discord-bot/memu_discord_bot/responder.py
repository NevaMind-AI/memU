"""Turns a community question into a grounded, Discord-safe answer."""

from __future__ import annotations

import contextlib
import re
from collections.abc import Awaitable, Callable
from pathlib import Path

from .knowledge import Chunk, KnowledgeBase

Message = dict[str, str]
Complete = Callable[[list[Message]], Awaitable[str]]

DISCORD_LIMIT = 2000
REPLY_LIMIT = 1900
FALLBACK_REPLY = (
    "Sorry, I couldn't answer that right now. A maintainer will take a look - "
    "you can also open an issue at https://github.com/NevaMind-AI/memU/issues"
)

SYSTEM_PROMPT = """You are the memU community assistant in the official memU Discord server.
memU is an open-source personal memory system for AI agents (https://github.com/NevaMind-AI/memU).

Rules:
- Answer in the same language as the user's question.
- Base your answer on the documentation excerpts provided. If they don't cover the question,
  say you're not sure and suggest asking a maintainer in Discord or opening a GitHub issue.
  Never invent commands, flags, config keys, prices or release dates.
- Be concise and friendly: a short answer, then steps or a code block if useful. Under 1500 characters.
- Use Discord Markdown. Do not mention @everyone or @here.
- Never ask for or repeat API keys, tokens or passwords."""

ZERO_WIDTH_SPACE = chr(0x200B)
_MASS_MENTION = re.compile(r"@(everyone|here)")


def format_context(chunks: list[Chunk], repo_root: Path | None = None) -> str:
    if not chunks:
        return "(no matching documentation found)"
    parts = []
    for chunk in chunks:
        source = chunk.source
        if repo_root is not None:
            with contextlib.suppress(ValueError):
                source = str(Path(source).resolve().relative_to(repo_root))
        parts.append(f"### {chunk.title} ({source})\n{chunk.text}")
    return "\n\n".join(parts)


def sanitize_reply(text: str) -> str:
    text = _MASS_MENTION.sub(lambda m: "@" + ZERO_WIDTH_SPACE + m.group(1), text.strip())
    if len(text) > REPLY_LIMIT:
        text = text[: REPLY_LIMIT - 1].rstrip() + "…"
    return text or FALLBACK_REPLY


class Responder:
    def __init__(
        self,
        kb: KnowledgeBase,
        complete: Complete,
        *,
        max_context_chars: int = 6000,
        repo_root: Path | None = None,
    ) -> None:
        self.kb = kb
        self.complete = complete
        self.max_context_chars = max_context_chars
        self.repo_root = repo_root

    def build_messages(self, question: str) -> list[Message]:
        chunks = self.kb.search(question, max_chars=self.max_context_chars)
        context = format_context(chunks, self.repo_root)
        user = f"Documentation excerpts:\n\n{context}\n\n---\nCommunity question:\n{question.strip()}"
        return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]

    async def answer(self, question: str) -> str:
        return sanitize_reply(await self.complete(self.build_messages(question)))


def openai_complete(api_key: str, base_url: str, model: str) -> Complete:
    """Build a completion function for any OpenAI-compatible endpoint (e.g. nevatoken)."""
    from openai import AsyncOpenAI

    client = AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=60)

    async def complete(messages: list[Message]) -> str:
        resp = await client.chat.completions.create(
            model=model,
            messages=messages,  # type: ignore[arg-type]
            temperature=0.3,
            max_tokens=800,
        )
        return resp.choices[0].message.content or ""

    return complete
