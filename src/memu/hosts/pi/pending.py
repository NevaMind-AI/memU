"""Resume settled Pi sessions deferred by a busy worker or the shared cooldown."""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from uuid import uuid4

from memu.hosts.base import TranscriptRead
from memu.hosts.bridging.layout import _atomic_write_json
from memu.hosts.pi.sessions import PiTranscriptSource

logger = logging.getLogger(__name__)


def _project(path: Path) -> bool:
    return path.parent.name == "sessions" and path.name.startswith("--") and path.name.endswith("--")


def pending_dir(base: Path, project: Path, provider: str | None, model: str | None) -> Path:
    """Never carry a deferred turn to another Pi home, provider or model."""
    group = json.dumps([str(project.parent), provider, model])
    return base / ".pi-pending" / hashlib.sha256(group.encode()).hexdigest()


def remember_session(directory: Path, session: Path) -> None:
    if _project(session.parent):
        # A concurrent submission must survive cleanup of an older notification.
        _atomic_write_json(directory / f"{uuid4()}.json", {"project": session.parent.name, "file": session.name})


class PiHookSource(PiTranscriptSource):
    """Keep the current project scan and add only individually signalled sessions."""

    def __init__(self, project: Path, directory: Path) -> None:
        super().__init__(project)
        self._directory = directory
        self._notices: dict[Path, list[Path]] = {}
        self._ends: dict[Path, int] = {}

    def discover(self) -> list[Path]:
        active = super().discover()
        if not _project(self.root()):
            return active
        for notice in self._directory.glob("*.json"):
            if notice.name.startswith("."):
                continue
            try:
                data = json.loads(notice.read_text(encoding="utf-8"))
                path = self.root().parent / data["project"] / data["file"]
                if path.parent.parent != self.root().parent or not _project(path.parent) or path.suffix != ".jsonl":
                    continue
                if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
                    continue
            except (OSError, ValueError, KeyError, TypeError) as exc:
                logger.warning("Cannot read deferred Pi session %s: %s", notice, exc)
                continue
            self._notices.setdefault(path, []).append(notice)
        return sorted(dict.fromkeys([*active, *self._notices]), key=lambda path: path.stat().st_mtime_ns, reverse=True)

    def key(self, path: Path) -> str:
        if path.parent != self.root() and path in self._notices:
            return PiTranscriptSource(path.parent).key(path)
        return super().key(path)

    def scan_region(self, path: Path) -> str:
        # An unchanged session in this project cannot rule out deferred work elsewhere.
        return self.key(path) if path in self._notices else super().scan_region(path)

    def read_incremental(self, path: Path, previous: dict[str, object] | None) -> TranscriptRead:
        read = super().read_incremental(path, previous)
        if path in self._notices:
            self._ends[path] = read.total_lines
        return read

    def acknowledge(self, manifest: Path) -> None:
        """Keep unread, failed and partially processed sessions eligible for retry."""
        if not self._ends or not manifest.is_file():
            return
        committed = json.loads(manifest.read_text(encoding="utf-8"))
        for path, end in self._ends.items():
            cursor = committed.get(self.key(path), {})
            if not cursor.get("partial") and cursor.get("lines", 0) >= end:
                for notice in self._notices[path]:
                    notice.unlink(missing_ok=True)
