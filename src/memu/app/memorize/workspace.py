"""Shared filesystem layout for prepared Memorize jobs."""

from dataclasses import dataclass
from pathlib import Path

BASE_DIR = "~/.memu"
TRACK_DIRS = {"memory": "memory", "skill": "skill"}


@dataclass(frozen=True)
class Workspace:
    base: Path

    @property
    def sessions(self) -> Path:
        return self.base / "sessions"

    @property
    def jobs(self) -> Path:
        return self.base / "jobs"

    @property
    def memory(self) -> Path:
        return self.base / TRACK_DIRS["memory"]

    @property
    def skill(self) -> Path:
        return self.base / TRACK_DIRS["skill"]

    @property
    def memory_manifest(self) -> Path:
        return self.base / ".memory_manifest.json"

    @property
    def resource_log(self) -> Path:
        return self.base / ".resource.tmp"

    @property
    def resources(self) -> Path:
        return self.base / "resources.md"

    @property
    def track_dirs(self) -> list[str]:
        return list(TRACK_DIRS.values())

    @property
    def commit_guard(self) -> Path:
        return self.base / ".memorize_commit_incomplete"
