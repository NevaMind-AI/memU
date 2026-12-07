"""Snapshot the mirrored recall files by content hash, diff them later.

The snapshot means "state as of the last successful commit": the first
``prepare`` bootstraps it from the store-derived mirror (committed content by
construction), and thereafter a successful ``commit`` records the versions it
actually submitted. Edits written during a commit remain available for a
later commit, as do files from an interrupted run (#518).
``commit`` re-hashes and diffs against the snapshot to learn which
files the agent actually created or modified; hashing content (not mtime, and
not the agent's own account of what it did) means a rewrite with identical
bytes is correctly seen as unchanged.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

from memu.hosts.bridging.layout import TRACK_DIRS
from memu.hosts.bridging.recall_files import _atomic_write_text, finalize_recall_file, read_recall_file


def _hash_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _iter_tracked(base_dir: Path, subdirs: list[str]) -> Iterator[tuple[str, Path]]:
    """Yield ``(relative-posix key, path)`` for every file under each subdir."""
    for subdir in subdirs:
        root = base_dir / subdir
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if path.is_file():
                yield path.relative_to(base_dir).as_posix(), path


def snapshot_tracked(base_dir: Path, subdirs: list[str], manifest_path: Path) -> None:
    """Record ``{relative-path: sha256}`` for the tracked files as they stand now."""
    manifest = {key: _hash_file(path) for key, path in _iter_tracked(base_dir, subdirs)}
    _write_manifest(manifest_path, manifest)


def diff_tracked(base_dir: Path, subdirs: list[str], manifest_path: Path) -> list[Path]:
    """Files created or content-changed since the snapshot, in stable order.

    Deletions are intentionally not returned — a file in the manifest but gone
    from disk is dropped silently. Surface those separately if/when the submit
    API grows a removal path.
    """
    baseline = _read_manifest(manifest_path)

    changed: list[Path] = []
    for key, path in _iter_tracked(base_dir, subdirs):
        if baseline.get(key) != _hash_file(path):
            changed.append(path)
    return changed


def stage_recall_files(base_dir: Path, manifest_path: Path) -> tuple[dict[str, str], dict[Path, dict[str, Any]]]:
    """Build a commit payload and hash the same bytes that are parsed."""
    track_by_dir = {subdir: track for track, subdir in TRACK_DIRS.items()}
    baseline = _read_manifest(manifest_path)
    snapshot: dict[str, str] = {}
    changed: dict[Path, dict[str, Any]] = {}
    for key, path in _iter_tracked(base_dir, list(track_by_dir)):
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            continue
        digest = hashlib.sha256(data).hexdigest()
        snapshot[key] = digest
        if baseline.get(key) != digest:
            track = track_by_dir[path.relative_to(base_dir).parts[0]]
            changed[path] = read_recall_file(path, track, data=data)
    return snapshot, changed


def finish_recall_files(
    base_dir: Path, manifest_path: Path, snapshot: dict[str, str], changed: dict[Path, dict[str, Any]]
) -> None:
    """Finalize submitted revisions and persist their baseline after backend success."""
    for path, recall_file in changed.items():
        key = path.relative_to(base_dir).as_posix()
        digest = finalize_recall_file(path, recall_file, submitted_digest=snapshot[key])
        if digest is None:
            del snapshot[key]
        else:
            snapshot[key] = digest
    _write_manifest(manifest_path, snapshot)


def _read_manifest(path: Path) -> dict[str, str]:
    try:
        return cast("dict[str, str]", json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return {}


def _write_manifest(path: Path, snapshot: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(path, json.dumps(snapshot, indent=2))
