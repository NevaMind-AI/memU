"""Identify Cursor turns without relying on transcript offsets or prompt text alone."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass

_USER_QUERY = re.compile(
    r"(?:<timestamp>[^\n]*</timestamp>\s*)?<user_query>\s*"
    r"(?:\[t[0-9]+u\][ \t]*\r?\n)?([\s\S]*?)\s*</user_query>"
)


def prompt_digest(prompt: str) -> str:
    return hashlib.sha256(prompt.strip().encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Turn:
    start: int
    end: int
    prompt: str
    key: str
    user_key: str
    answered: bool


def transcript_turns(records: list[tuple[int, str]], end: int) -> list[Turn]:
    """Hash conversation records, ignoring the volatile metadata between them."""
    turns: list[Turn] = []
    occurrences: Counter[str] = Counter()
    start = 0
    prompt: str | None = None
    digest = hashlib.sha256()
    answered = False
    user_key = ""
    for index, record in records:
        entry = json.loads(record)
        if entry["role"] == "user":
            content = entry["message"]["content"]
            if isinstance(content, list):
                content = "\n".join(
                    block["text"]
                    for block in content
                    if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str)
                )
            if content.strip():
                if prompt is not None:
                    turns.append(_turn(start, index, prompt, digest.hexdigest(), user_key, answered, occurrences))
                wrapped = _USER_QUERY.fullmatch(content.strip())
                start, prompt = index, prompt_digest(wrapped[1] if wrapped else content)
                user_key = hashlib.sha256(record.encode("utf-8")).hexdigest()
                digest = hashlib.sha256()
                answered = False
        else:
            answered = True
        digest.update(record.encode("utf-8"))
        digest.update(b"\n")
    if prompt is not None:
        turns.append(_turn(start, end, prompt, digest.hexdigest(), user_key, answered, occurrences))
    return turns


def _turn(
    start: int, end: int, prompt: str, fingerprint: str, user_key: str, answered: bool, occurrences: Counter[str]
) -> Turn:
    occurrences[fingerprint] += 1
    return Turn(start, end, prompt, f"{fingerprint}:{occurrences[fingerprint]}", user_key, answered)
