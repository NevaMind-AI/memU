"""Snapshot the mirrored recall files by content hash, diff them later.

The snapshot means "state as of the last successful commit": the first
``prepare`` bootstraps it from the store-derived mirror (committed content by
construction), and thereafter only a successful ``commit`` re-takes it — so
files a crashed run wrote but never committed keep diffing until they land
(#518). ``commit`` re-hashes and diffs against the snapshot to learn which
files the agent actually created or modified; hashing content (not mtime, and
not the agent's own account of what it did) means a rewrite with identical
bytes is correctly seen as unchanged.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import tempfile
from collections.abc import Iterator
from pathlib import Path


def hash_file(path: Path) -> str:
    """Return the SHA-256 hex digest of ``path``."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


_hash_file = hash_file


def _atomic_write_json(path: Path, payload: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, indent=2))
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _iter_tracked(base_dir: Path, subdirs: list[str]) -> Iterator[tuple[str, Path]]:
    """Yield ``(relative-posix key, path)`` for Markdown recall files under each subdir."""
    for subdir in subdirs:
        root = base_dir / subdir
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if path.suffix.lower() in {".md", ".markdown"} and path.is_file():
                yield path.relative_to(base_dir).as_posix(), path


def snapshot_tracked(base_dir: Path, subdirs: list[str], manifest_path: Path) -> None:
    """Record ``{relative-path: sha256}`` for the tracked files as they stand now."""
    manifest = {key: hash_file(path) for key, path in _iter_tracked(base_dir, subdirs)}
    _atomic_write_json(manifest_path, manifest)


def load_manifest(manifest_path: Path) -> dict[str, str]:
    """Load the tracked manifest map, or return empty if none exists."""
    if not manifest_path.exists():
        return {}
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return {}
    return {str(key): str(value) for key, value in raw.items()}


def save_manifest(manifest_path: Path, manifest: dict[str, str]) -> None:
    """Persist a tracked manifest map atomically."""
    _atomic_write_json(manifest_path, manifest)


def diff_tracked(base_dir: Path, subdirs: list[str], manifest_path: Path) -> list[Path]:
    """Files created or content-changed since the snapshot, in stable order.

    Deletions are intentionally not returned — a file in the manifest but gone
    from disk is dropped silently. Surface those separately if/when the submit
    API grows a removal path.
    """
    baseline = load_manifest(manifest_path)

    changed: list[Path] = []
    for key, path in _iter_tracked(base_dir, subdirs):
        if baseline.get(key) != hash_file(path):
            changed.append(path)
    return changed
