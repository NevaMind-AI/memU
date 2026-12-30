"""Codex moves rollouts between dated sessions and a flat archive."""

import json
import os
from pathlib import Path

import pytest

from memu.hosts.bridging.transcripts import prepare_transcripts, promote_session_changes
from memu.hosts.codex.sessions import CodexTranscriptSource

_THREAD = "01a15738-c76e-7661-a46c-6e3126d0d81a"
_FILENAME = f"rollout-2026-10-20T10-00-00-{_THREAD}.jsonl"
_KEY = f"2026/10/20/{_FILENAME}"


def _turn(text: str) -> str:
    return json.dumps({"type": "response_item", "payload": {"type": "message", "role": "user", "content": text}}) + "\n"


def test_archive_and_restore_share_committed_progress(tmp_path: Path) -> None:
    root = tmp_path / "sessions"
    path = root / _KEY
    path.parent.mkdir(parents=True)
    archive = tmp_path / "archived_sessions" / _FILENAME
    archive.parent.mkdir()
    out, manifest, pending = tmp_path / "out", tmp_path / "manifest", tmp_path / "pending"

    def prepare() -> int:
        return prepare_transcripts(
            CodexTranscriptSource(root),
            out,
            manifest,
            10,
            pending,
            stage_changes_only=True,
            coalesce_small_sessions=True,
        )

    path.write_text(_turn("Spanish"), encoding="utf-8")
    assert prepare() == 1
    promote_session_changes(manifest, pending)
    path.write_text(_turn("Spanish") + _turn("English"), encoding="utf-8")
    path.rename(archive)
    for _ in range(2):  # A prepare without a successful commit must be retryable.
        assert prepare() == 1
        assert json.loads(manifest.read_text(encoding="utf-8"))[_KEY]["lines"] == 1
        for name in ("1.jsonl", "1_full.jsonl"):
            assert (out / name).read_text(encoding="utf-8") == _turn("English")
    promote_session_changes(manifest, pending)
    assert json.loads(manifest.read_text(encoding="utf-8"))[_KEY]["lines"] == 2

    (root / "second.jsonl").write_text(_turn("French"), encoding="utf-8")
    assert prepare() == 1
    assert (out / "1.jsonl").read_text(encoding="utf-8") == _turn("French")
    promote_session_changes(manifest, pending)
    archive.rename(path)
    os.utime(path, None)
    assert prepare() == 0
    with path.open("a", encoding="utf-8") as handle:
        handle.write(_turn("German"))
    assert prepare() == 1
    assert (out / "1.jsonl").read_text(encoding="utf-8") == _turn("German")


def test_archive_resumes_legacy_cursor_despite_unchanged_active_file(tmp_path: Path) -> None:
    root = tmp_path / "sessions"
    root.mkdir()
    archive = tmp_path / "archived_sessions" / _FILENAME
    archive.parent.mkdir()
    archive.write_text(_turn("old") + _turn("new") + _turn("last"), encoding="utf-8")
    os.utime(archive, (1, 1))
    (root / "active.jsonl").write_text(_turn("seen"), encoding="utf-8")
    out, manifest, pending = tmp_path / "out", tmp_path / "manifest", tmp_path / "pending"
    manifest.write_text(json.dumps({_KEY: {"lines": 1}, "active.jsonl": {"lines": 1}}), encoding="utf-8")
    source = CodexTranscriptSource(root)
    assert prepare_transcripts(source, out, manifest, 1, pending, skip_sessions=[_THREAD]) == 0
    for text in ("new", "last"):
        assert prepare_transcripts(source, out, manifest, 1, pending, memory_budget_bytes=1) == 1
        rows = (out / "1.jsonl").read_text(encoding="utf-8").splitlines()
        assert [row for row in rows if "payload" in json.loads(row)] == [_turn(text).strip()]
        pending.replace(manifest)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0


@pytest.mark.parametrize("case", ["untracked", "custom", "active"])
def test_archive_does_not_import_unrelated_or_duplicate_history(tmp_path: Path, case: str) -> None:
    root = tmp_path / ("custom" if case == "custom" else "sessions")
    root.mkdir()
    archive = tmp_path / "archived_sessions" / _FILENAME
    archive.parent.mkdir()
    archive.write_text(_turn("old") + _turn("archived"), encoding="utf-8")
    out, manifest, pending = tmp_path / "out", tmp_path / "manifest", tmp_path / "pending"
    if case != "untracked":
        manifest.write_text(json.dumps({_KEY: {"lines": 1}}), encoding="utf-8")
    if case == "active":
        (root / _KEY).parent.mkdir(parents=True)
        (root / _KEY).write_text(_turn("old") + _turn("live"), encoding="utf-8")
    count = prepare_transcripts(CodexTranscriptSource(root), out, manifest, 10, pending)
    assert count == (1 if case == "active" else 0)
    if count:
        assert (out / "1.jsonl").read_text(encoding="utf-8") == _turn("live")


def test_archive_skips_unchanged_logs_but_handles_another_move(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "sessions"
    path = root / _KEY
    path.parent.mkdir(parents=True)
    path.write_text(_turn("first"), encoding="utf-8")
    source = CodexTranscriptSource(root)
    out, manifest, pending = tmp_path / "out", tmp_path / "manifest", tmp_path / "pending"
    assert prepare_transcripts(source, out, manifest, 10, pending) == 1
    pending.replace(manifest)
    archive = tmp_path / "archived_sessions" / _FILENAME
    archive.parent.mkdir()
    path.rename(archive)
    with monkeypatch.context() as patch:
        patch.setattr(source, "_iter_jsonl_records", lambda _: pytest.fail("unchanged archive was read"))
        assert prepare_transcripts(source, out, manifest, 10, pending) == 0
    archive.rename(path)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(_turn("another edit"))
    path.rename(archive)
    assert prepare_transcripts(source, out, manifest, 10, pending) == 1
    assert (out / "1.jsonl").read_text(encoding="utf-8") == _turn("another edit")
