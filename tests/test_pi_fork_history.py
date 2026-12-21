"""Pi /fork copies the path to the selected turn into a new session."""

from __future__ import annotations

import json
from pathlib import Path

from memu.hosts.bridging.transcripts import prepare_transcripts
from memu.hosts.pi.sessions import PiTranscriptSource


def _message(uid: str, text: str, role: str = "user") -> dict:
    message = {"role": role, "content": [{"type": "text", "text": text}]}
    return {"type": "message", "id": uid, "message": message}


def _session(path: Path, rows: list[dict], parent: Path | None = None) -> None:
    header = {"type": "session", "version": 3, "id": path.stem}
    if parent:
        header["parentSession"] = str(parent)
    path.write_text("".join(json.dumps(r) + "\n" for r in [header, *rows]), encoding="utf-8")


def test_fork_excludes_committed_history_on_both_tracks(tmp_path: Path) -> None:
    root = tmp_path / "sessions"
    root.mkdir()
    parent, fork = root / "parent.jsonl", root / "fork.jsonl"
    old = _message("a", "Spanish")
    tool = _message("b", "old result", "toolResult")
    _session(parent, [old, _message("other", "another branch"), tool])
    _session(fork, [old, tool, _message("c", "math")], parent)
    manifest, pending, out = tmp_path / "manifest", tmp_path / "pending", tmp_path / "out"
    manifest.write_text('{"parent.jsonl":{"lines":4}}', encoding="utf-8")
    source = PiTranscriptSource(root)
    assert prepare_transcripts(source, out, manifest, 10, pending, skip_sessions=["parent"]) == 1
    for name in ("1.jsonl", "1_full.jsonl"):
        assert json.loads((out / name).read_text())["message"]["content"][0]["text"] == "math"
    assert json.loads(pending.read_text())[fork.name]["lines"] == 4
    pending.replace(manifest)
    assert prepare_transcripts(source, out, manifest, 10, pending) == 0


def test_only_skip_verified_committed_messages(tmp_path: Path) -> None:
    root = tmp_path / "sessions"
    root.mkdir()
    parent, fork = root / "parent.jsonl", root / "fork.jsonl"
    first, second = _message("a", "old"), _message("b", "keep")
    _session(parent, [first, second])
    _session(fork, [first, second, _message("c", "new")], parent)
    source = PiTranscriptSource(root)
    manifest, pending, out = tmp_path / "manifest", tmp_path / "pending", tmp_path / "out"

    def prepared(lines: int) -> list[str]:
        manifest.write_text(json.dumps({parent.name: {"lines": lines}}), encoding="utf-8")
        assert prepare_transcripts(source, out, manifest, 10, pending, skip_sessions=["parent"]) == 1
        return [json.loads(r)["message"]["content"][0]["text"] for r in (out / "1.jsonl").read_text().splitlines()]

    assert prepared(0) == ["old", "keep", "new"]
    assert prepared(2) == ["keep", "new"]
    _session(fork, [_message("a", "edited"), _message("d", "keep")], parent)
    assert prepared(3) == ["edited", "keep"]
    _session(fork, [first, second])
    assert prepared(3) == ["old", "keep"]
    _session(fork, [first, second], tmp_path.parent / parent.name)
    assert prepared(3) == ["old", "keep"]


def test_fully_inherited_child_stages_progress_then_accepts_new_turn(tmp_path: Path) -> None:
    root = tmp_path / "sessions"
    root.mkdir()
    parent, fork = root / "parent.jsonl", root / "fork.jsonl"
    old = _message("a", "old")
    _session(parent, [old])
    _session(fork, [old], parent)
    manifest, pending, out = tmp_path / "manifest", tmp_path / "pending", tmp_path / "out"
    manifest.write_text('{"parent.jsonl":{"lines":2}}', encoding="utf-8")
    source = PiTranscriptSource(root)
    assert prepare_transcripts(source, out, manifest, 10, pending, skip_sessions=["parent"]) == 0
    assert json.loads(pending.read_text())[fork.name]["lines"] == 2
    pending.replace(manifest)
    _session(fork, [old, _message("b", "new")], parent)
    assert prepare_transcripts(source, out, manifest, 10, pending, skip_sessions=["parent"]) == 1
    assert json.loads((out / "1.jsonl").read_text())["message"]["content"][0]["text"] == "new"
