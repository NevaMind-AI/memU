"""Identify Cursor turns without relying on transcript offsets or prompt text alone."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime

_USER_QUERY = re.compile(
    r"(?:<timestamp>[^\n]*</timestamp>\s*)?<user_query>\s*"
    r"(?:\[t[0-9]+u\][ \t]*\r?\n)?([\s\S]*?)\s*</user_query>"
)
_NUMBERED_QUERY = re.compile(r"<user_query>\s*\[t([0-9]{1,12})u\][ \t]*\r?\n")

_TIMESTAMP_QUERY = re.compile(
    r"^<timestamp>[^,\n]+, ([A-Za-z]{3} \d{1,2}, \d{4}, \d{1,2}:\d{2} [AP]M) "
    r"\(UTC(?:([+-])(\d{1,2})(?::([0-5]\d))?)?\)</timestamp>"
)
NS_PER_MINUTE = 60_000_000_000


def _prompt_minute(text: str) -> int | None:
    """Read the agent's minute-resolution prompt time, including its UTC offset."""
    match = _TIMESTAMP_QUERY.match(text)
    if match is None:
        return None
    local, sign, hours, minutes = match.groups()
    try:
        instant = datetime.strptime(local, "%b %d, %Y, %I:%M %p").replace(tzinfo=UTC)
    except ValueError:
        return None
    offset = int(hours or "0") * 60 + int(minutes or "0")
    if offset >= 24 * 60:
        return None
    return int(instant.timestamp()) // 60 + (offset if sign == "-" else -offset)


def prompt_digest(prompt: str) -> str:
    return hashlib.sha256(prompt.strip().encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Turn:
    start: int
    end: int
    prompt: str
    key: str
    user_key: str
    identity: str
    answered: bool
    end_status: str | None
    number: int | None
    prompt_minute: int | None

    @property
    def numbered(self) -> bool:
        return self.number is not None

    def is_ready(self, requires_end: bool) -> bool:
        return self.answered and (not requires_end or self.end_status == "success")

    def extends(self, fingerprint: str, content: list[tuple[int, str]]) -> bool:
        """Recognize a receipt pinned to an earlier prefix of this reply."""
        expected, _, _ = fingerprint.partition(":")
        digest = hashlib.sha256()
        for index, record in content:
            if self.start <= index < self.end:
                digest.update(record.encode("utf-8"))
                digest.update(b"\n")
                if digest.hexdigest() == expected:
                    return True
        return False


def match_submission_identity(turns: list[Turn], identity: str) -> list[Turn]:
    """Prefer the captured occurrence, allowing a rewrite to move that raw prompt."""
    exact = [turn for turn in turns if turn.identity == identity]
    user_key, _, _ = identity.rpartition(":")
    return exact or [turn for turn in turns if turn.user_key == user_key]


def uses_end_markers(turns: list[Turn]) -> bool:
    return any(turn.end_status is not None or turn.numbered for turn in turns)


def transcript_turns(entries: list[tuple[int, str]], records: list[str]) -> list[Turn]:
    """Hash conversation records bounded by a prompt and Cursor's end marker."""
    turns: list[Turn] = []
    occurrences: Counter[str] = Counter()
    prompts: Counter[str] = Counter()
    start = 0
    prompt: str | None = None
    digest = hashlib.sha256()
    answered = False
    user_key = ""
    number: int | None = None
    minute: int | None = None
    last_content = -1

    def close(active_prompt: str, end: int, status: str | None) -> None:
        fingerprint = digest.hexdigest()
        occurrences[fingerprint] += 1
        turns.append(
            Turn(
                start,
                end,
                active_prompt,
                f"{fingerprint}:{occurrences[fingerprint]}",
                user_key,
                f"{user_key}:{prompts[user_key]}",
                answered,
                status,
                number,
                minute,
            )
        )

    for index, record in entries:
        if prompt is not None and (ending := _first_end(records, last_content + 1, index)) is not None:
            close(prompt, *ending)
            prompt = None
        entry = json.loads(record)
        if entry["role"] == "user":
            text = _user_text(entry["message"]["content"])
            if text:
                if prompt is not None:
                    close(prompt, index, None)
                numbered = _NUMBERED_QUERY.search(text)
                number = int(numbered[1]) if numbered else None
                wrapped = _USER_QUERY.fullmatch(text)
                minute = _prompt_minute(text) if wrapped is not None and number is None else None
                start, prompt = index, prompt_digest(wrapped[1] if wrapped else text)
                user_key = hashlib.sha256(record.encode("utf-8")).hexdigest()
                prompts[user_key] += 1
                digest = hashlib.sha256()
                answered = False
        else:
            answered = True
        if prompt is not None:
            digest.update(record.encode("utf-8"))
            digest.update(b"\n")
        last_content = index

    if prompt is not None:
        end, status = _first_end(records, last_content + 1, len(records)) or (len(records), None)
        close(prompt, end, status)
    return turns


def _user_text(content: str | list[object]) -> str:
    if isinstance(content, str):
        return content.strip()
    return "\n".join(
        block["text"]
        for block in content
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str)
    ).strip()


def _first_end(records: list[str], start: int, end: int) -> tuple[int, str] | None:
    for index in range(start, end):
        record = records[index]
        if '"turn_ended"' not in record:
            continue
        try:
            event = json.loads(record)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and event.get("type") == "turn_ended":
            status = event.get("status")
            return index + 1, status if isinstance(status, str) else ""
    return None
