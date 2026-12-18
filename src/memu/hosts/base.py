"""The host seam: where a session log lives, and how to read one record of it.

This is deliberately the *only* abstraction between hosts. Everything else the
bridging task does — staged per-session cursors, the job-instruction templates,
the content-hash snapshot/diff of the mirrored recall files, the commit back into
memU — is host-agnostic and already lives in :mod:`memu.hosts.bridging`.

So a second host is a :class:`TranscriptSource` and a thin CLI, and nothing else.
If a host ever needs to fork the pipeline, that is a signal the seam is drawn in
the wrong place — widen this class rather than copying `bridging/`.
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import ClassVar, Literal

from memu.app.memorize.dehydrate import _load_dict

TranscriptTrack = Literal["memory", "skill"]


def is_user_message_record(record: str) -> bool:
    """Return True if a JSON record carries ``role == 'user'`` at known nesting positions."""
    entry = _load_dict(record)
    if entry is None:
        return False
    if entry.get("role") == "user":
        return True
    for nested_key in ("message", "payload"):
        nested = entry.get(nested_key)
        if isinstance(nested, dict) and nested.get("role") == "user":
            return True
    return False


def extract_record_cwd(record: str) -> str | None:
    """Extract workspace ``cwd`` metadata from a raw or projected record when present."""
    entry = _load_dict(record)
    if entry is None:
        return None
    for candidate in (entry, entry.get("payload"), entry.get("message")):
        if isinstance(candidate, dict):
            cwd = candidate.get("cwd")
            if isinstance(cwd, str) and cwd.strip():
                return cwd.strip()
    return None


class RecordKind(Enum):
    """Which of the two transcripts a session record belongs in.

    Each session is sliced into two files, because the two mining jobs want
    different things: the **memory** job reads the conversation alone (what the
    user said they want), while the **skill** job also needs the tool calls (how
    the work was actually done).
    """

    MESSAGE = "message"
    """A user or assistant turn — appears in both transcripts."""

    TOOL = "tool"
    """A tool call or its output — appears only in the full transcript."""

    OTHER = "other"
    """Anything else (session metadata, reasoning traces, …) — dropped."""


class TranscriptReadError(RuntimeError):
    """A recoverable failure to read one transcript container or session."""

    def __init__(self, path: Path, cause: BaseException) -> None:
        self.path = path
        self.cause = cause
        super().__init__(f"could not read transcript data from {path}: {cause}")


@dataclass(frozen=True)
class TranscriptRead:
    """One source-owned incremental read and the cursor to stage after it."""

    records: list[str]
    start: int
    cursor: dict[str, object]
    offset: int = 0
    prior_records: tuple[str, ...] = ()
    prior_compaction_summary: str | None = None

    @property
    def total_lines(self) -> int:
        return self.offset + len(self.records)

    @property
    def new_start(self) -> int:
        return max(0, self.start - self.offset)

    @property
    def changed(self) -> bool:
        return self.total_lines > self.start


class TranscriptSource(ABC):
    """One host's on-disk session log.

    The defaults assume one JSON object per line, which is what both Codex and
    Claude Code write. A host with a different container overrides
    :meth:`discover`, :meth:`read_records`, and :meth:`timestamp`; a host that is
    merely *shaped* differently only needs :meth:`classify`.
    """

    name: ClassVar[str]
    """Short host id. Names the binary (``memu-codex``) and scopes the cursor file."""

    @abstractmethod
    def root(self) -> Path:
        """Absolute directory holding the raw session logs."""

    @abstractmethod
    def classify(self, record: str) -> RecordKind:
        """Bucket one raw record. This *is* the host's log schema — the real seam."""

    def sanitize(self, path: Path, record: str) -> str:
        """Rewrite one kept record before it enters a prepared transcript."""
        return record

    def project_track(self, clean: str, track: TranscriptTrack) -> str | None:
        """Project a sanitized record onto the ``memory`` or ``skill`` track.

        Defaults to keeping ``clean`` unchanged so custom sources stay compatible;
        returning ``None`` omits a record that carries no signal for ``track``.
        """
        return clean

    def compaction_summary(self, record: str) -> str | None:
        """Return summary text when ``record`` is a compaction boundary, else ``None``.

        Hosts that log a structural marker without inline summary text return ``""``
        so callers can still recognize the compaction boundary.
        """
        del record
        return None

    def is_compaction_boundary(self, record: str) -> bool:
        """True when ``record`` marks an upstream conversation compaction boundary."""
        return self.compaction_summary(record) is not None

    def is_turn_start(self, record: str) -> bool:
        """True when ``record`` begins a user turn suitable as a split boundary."""
        return self.classify(record) is RecordKind.MESSAGE and is_user_message_record(record)

    def cwd(self, record: str) -> str | None:
        """Extract workspace ``cwd`` metadata from a raw record when present."""
        return extract_record_cwd(record)

    def exists(self) -> bool:
        """Whether the host has a session log here at all — the prepare gate.

        Directory-shaped hosts get this for free; a host whose log is a single
        file (Hermes's SQLite store) overrides it to check that file.
        """
        return self.root().is_dir()

    def discover(self) -> list[Path]:
        """Session files under :meth:`root`, most-recently-modified first.

        Newest-first is load-bearing: the cursor scan stops at the first
        already-seen file, which is only sound if no older file can hold newer
        content.
        """
        root = self.root()
        if not root.is_dir():
            return []
        files = [path for path in root.rglob("*.jsonl") if path.is_file()]
        files.sort(key=lambda path: path.stat().st_mtime, reverse=True)
        return files

    def _iter_jsonl_records(self, path: Path) -> Iterator[str]:
        """Stream one JSONL file record-by-record with incomplete-EOF tolerance."""
        try:
            with path.open("rb") as handle:
                for chunk in handle:
                    for raw in chunk.splitlines(keepends=True):
                        terminated = raw.endswith((b"\n", b"\r"))
                        try:
                            record = raw.decode("utf-8").strip()
                            if record and not terminated:
                                json.loads(record)
                        except (UnicodeDecodeError, json.JSONDecodeError):
                            if terminated:
                                raise
                            # The writer may still be appending this record. Leave it out of the line cursor.
                            continue
                        if record:
                            yield record
                    if not chunk.endswith(b"\n"):
                        # This read reached EOF. A later read might see only the appended suffix.
                        break
        except (OSError, UnicodeDecodeError) as exc:
            raise TranscriptReadError(path, exc) from exc

    def read_records(self, path: Path) -> list[str]:
        """Read a session in order, reporting an unreadable file as ``TranscriptReadError``."""
        return list(self._iter_jsonl_records(path))

    def _read_incremental_stream(self, path: Path, start: int) -> TranscriptRead:
        """Skip already-committed lines without holding huge history in memory."""
        tail: list[str] = []
        prior_ring: deque[str] = deque(maxlen=16)
        last_compaction: str | None = None
        total = 0
        for record in self._iter_jsonl_records(path):
            if total < start:
                if (summary := self.compaction_summary(record)) is not None:
                    last_compaction = summary
                elif self.classify(record) is RecordKind.MESSAGE:
                    if len(record) <= 65_536:
                        prior_ring.append(record)
                    elif projected := self.project_track(self.sanitize(path, record), "memory"):
                        prior_ring.append(projected)
            else:
                tail.append(record)
            total += 1
        return TranscriptRead(
            records=tail,
            start=start,
            cursor={"lines": total},
            offset=start,
            prior_records=tuple(prior_ring),
            prior_compaction_summary=last_compaction,
        )

    def read_incremental(self, path: Path, previous: dict[str, object] | None) -> TranscriptRead:
        """Read a session and interpret its cursor; append-only lines are the default."""
        start = previous.get("lines", 0) if previous else 0
        if not isinstance(start, int) or start < 0:
            start = 0
        if (
            start > 0
            and type(self).read_records is TranscriptSource.read_records
            and "read_records" not in self.__dict__
        ):
            return self._read_incremental_stream(path, start)
        records = self.read_records(path)
        return TranscriptRead(records=records, start=start, cursor={"lines": len(records)})

    def timestamp(self, record: str) -> str | None:
        """The record's timestamp, if it carries one. Recorded in the cursor file."""
        try:
            value = json.loads(record).get("timestamp")
        except (json.JSONDecodeError, AttributeError):
            return None
        return value if isinstance(value, str) else None

    def key(self, path: Path) -> str:
        """The cursor-file key for a session — its path relative to :meth:`root`."""
        return path.relative_to(self.root()).as_posix()

    def scan_region(self, path: Path) -> str:
        """The independently newest-first discovery region containing ``path``.

        Ordinary file-backed sources have one region. Composite sources override
        this so an unchanged session in one root does not hide newer history in
        another root.
        """
        return "default"

    def session_id(self, path: Path) -> str:
        """The host's own id for this session — what it reports in the environment.

        Used to recognise the bridging run's own session and skip it (#606), so
        this must line up with
        :attr:`~memu.hosts.host_cli.HostSpec.session_id_env`'s value. The
        default holds wherever the session is named by its id: every
        ``<sessionId>.jsonl`` host, and Hermes's virtual paths alike. A host
        whose file name carries more than the id (Codex's
        ``rollout-<timestamp>-<uuid>.jsonl``) overrides this.
        """
        return path.stem
