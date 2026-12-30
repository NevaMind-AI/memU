"""A tiny keyword index over Markdown docs, used to ground LLM answers.

No embeddings or extra services: the bot only needs a few relevant sections of
README.md and docs/site to put in the prompt.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

_HEADING = re.compile(r"^#{1,4}\s+(.*)$")
_WORD = re.compile(r"[a-z0-9][a-z0-9_\-.]*")
_CJK = re.compile(f"[{chr(0x4E00)}-{chr(0x9FFF)}]+")  # CJK unified ideographs
_STOPWORDS = frozenset([
    "a",
    "an",
    "and",
    "are",
    "be",
    "can",
    "do",
    "does",
    "for",
    "from",
    "how",
    "i",
    "in",
    "is",
    "it",
    "my",
    "of",
    "on",
    "or",
    "the",
    "this",
    "to",
    "what",
    "when",
    "where",
    "which",
    "why",
    "with",
    "you",
])
MAX_CHUNK_CHARS = 1500


@dataclass(frozen=True)
class Chunk:
    source: str
    title: str
    text: str


def tokenize(text: str) -> list[str]:
    lowered = text.lower()
    tokens = [w.strip(".-") for w in _WORD.findall(lowered)]
    tokens = [t for t in tokens if t and t not in _STOPWORDS]
    for run in _CJK.findall(lowered):
        if len(run) == 1:
            tokens.append(run)
        tokens.extend(run[i : i + 2] for i in range(len(run) - 1))
    return tokens


def split_markdown(text: str, source: str) -> list[Chunk]:
    """Split a Markdown file into heading sections, capped at MAX_CHUNK_CHARS each."""
    chunks: list[Chunk] = []
    title = source
    lines: list[str] = []

    def flush() -> None:
        body = "\n".join(lines).strip()
        while body:
            chunks.append(Chunk(source=source, title=title, text=body[:MAX_CHUNK_CHARS]))
            body = body[MAX_CHUNK_CHARS:].strip()

    for line in text.splitlines():
        match = _HEADING.match(line)
        if match:
            flush()
            lines = []
            title = match.group(1).strip()
        lines.append(line)
    flush()
    return chunks


class KnowledgeBase:
    def __init__(self, chunks: list[Chunk]) -> None:
        self.chunks = chunks
        self._tf = [Counter(tokenize(c.title + "\n" + c.text)) for c in chunks]
        df: Counter[str] = Counter()
        for tf in self._tf:
            df.update(tf.keys())
        n = max(len(chunks), 1)
        self._idf = {term: math.log(1 + n / count) for term, count in df.items()}

    @classmethod
    def from_paths(cls, paths: tuple[str, ...] | list[str]) -> KnowledgeBase:
        chunks: list[Chunk] = []
        for raw in paths:
            path = Path(raw)
            files = sorted(path.rglob("*.md")) if path.is_dir() else [path]
            for file in files:
                # Skip the Chinese mirror of the site: the English pages carry the same content.
                if "zh" in file.parts or not file.is_file():
                    continue
                chunks.extend(split_markdown(file.read_text(encoding="utf-8", errors="ignore"), str(file)))
        return cls(chunks)

    def search(self, query: str, max_chars: int = 6000, top_k: int = 6) -> list[Chunk]:
        terms = set(tokenize(query))
        if not terms:
            return []
        scored = []
        for idx, tf in enumerate(self._tf):
            score = sum((1 + math.log(tf[t])) * self._idf.get(t, 0.0) for t in terms if tf[t])
            if score > 0:
                scored.append((score, idx))
        scored.sort(key=lambda item: (-item[0], item[1]))

        picked: list[Chunk] = []
        used = 0
        for _, idx in scored[:top_k]:
            chunk = self.chunks[idx]
            if used + len(chunk.text) > max_chars and picked:
                break
            picked.append(chunk)
            used += len(chunk.text)
        return picked
