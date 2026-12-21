"""Pi's project hook and the manual sessions root see the same transcript."""

import json
import os
from pathlib import Path

import pytest

from memu.hosts.bridging.transcripts import prepare_transcripts, promote_session_changes
from memu.hosts.pi.sessions import PiTranscriptSource

_FILE = "2026-09-02T10-31-41-043Z_01a061ac-aaf3-7f05-a295-d95115fef655.jsonl"
_KEY = f"--project-a--/{_FILE}"


def _turn(text: str) -> str:
    return json.dumps({"type": "message", "message": {"role": "user", "content": text}}) + "\n"


@pytest.mark.parametrize("manual_first", [True, False])
def test_switching_entry_points_only_prepares_new_turns(tmp_path: Path, manual_first: bool) -> None:
    root = tmp_path / "sessions"
    log = root / _KEY
    log.parent.mkdir(parents=True)
    log.write_text(_turn("Spanish"), encoding="utf-8")
    out, manifest, pending = tmp_path / "out", tmp_path / "manifest", tmp_path / "pending"
    manual, hook = PiTranscriptSource(root), PiTranscriptSource(log.parent)
    first, second = (manual, hook) if manual_first else (hook, manual)

    def prepare(source: PiTranscriptSource) -> int:
        return prepare_transcripts(source, out, manifest, 10, pending, stage_changes_only=True)

    assert prepare(first) == 1
    promote_session_changes(manifest, pending)
    assert prepare(second) == 0
    with log.open("a", encoding="utf-8") as stream:
        stream.write(_turn("7+5?"))
    for _ in range(2):
        assert prepare(second) == 1
        for name in ("1.jsonl", "1_full.jsonl"):
            assert (out / name).read_text(encoding="utf-8") == _turn("7+5?")
    promote_session_changes(manifest, pending)
    assert prepare(first) == 0
    assert json.loads(manifest.read_text(encoding="utf-8")) == {_KEY: {"lines": 2, "last_timestamp": None}}


@pytest.mark.parametrize(("bare", "qualified"), [(2, 0), (2, 1), (1, 2)])
def test_furthest_committed_position_wins_during_upgrade(tmp_path: Path, bare: int, qualified: int) -> None:
    root = tmp_path / "sessions"
    log = root / _KEY
    log.parent.mkdir(parents=True)
    log.write_text(_turn("old") + _turn("also old") + _turn("new"), encoding="utf-8")
    os.utime(log, (1, 1))
    (root / "recent.jsonl").write_text(_turn("seen"), encoding="utf-8")
    out, manifest, pending = tmp_path / "out", tmp_path / "manifest", tmp_path / "pending"
    state = {_FILE: {"lines": bare, "partial": True}, "recent.jsonl": {"lines": 1}}
    if qualified:
        state[_KEY] = {"lines": qualified, "partial": True}
    manifest.write_text(json.dumps(state), encoding="utf-8")
    assert prepare_transcripts(PiTranscriptSource(root), out, manifest, 10, pending, stage_changes_only=True) == 1
    assert (out / "1.jsonl").read_text(encoding="utf-8") == _turn("new")
    promote_session_changes(manifest, pending)
    assert json.loads(manifest.read_text(encoding="utf-8"))[_KEY]["lines"] == 3
    assert prepare_transcripts(PiTranscriptSource(log.parent), out, manifest, 10, pending) == 0


def test_custom_folder_and_separate_project_keys_are_preserved(tmp_path: Path) -> None:
    custom = tmp_path / "custom"
    assert PiTranscriptSource(custom).key(custom / _FILE) == _FILE
    root = tmp_path / "sessions"
    other = root / "--project-b--" / _FILE
    other.parent.mkdir(parents=True)
    other.write_text(_turn("different chat"), encoding="utf-8")
    manifest = tmp_path / "manifest"
    manifest.write_text(json.dumps({_KEY: {"lines": 1}}), encoding="utf-8")
    assert prepare_transcripts(PiTranscriptSource(other.parent), tmp_path / "out", manifest, 10, tmp_path / "p") == 1
