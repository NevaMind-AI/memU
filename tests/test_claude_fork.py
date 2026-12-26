"""Claude Code forks copy message UUIDs into a different session log."""

import json
import os
from pathlib import Path

import pytest

from memu.hosts.bridging.transcripts import prepare_transcripts
from memu.hosts.claude_code.desktop_sessions import ClaudeDesktopTranscriptSource


def _row(uid: str, text: str, role: str = "user") -> str:
    return json.dumps({"type": role, "uuid": uid, "message": {"role": role, "content": text}}) + "\n"


@pytest.mark.parametrize("committed", [1, 2])
def test_fork_skips_only_committed_messages_despite_different_metadata(tmp_path: Path, committed: int) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    source = ClaudeDesktopTranscriptSource(logs, cowork_roots=[])
    out, manifest, pending = tmp_path / "out", tmp_path / "manifest", tmp_path / "pending"
    old = _row("a", "Use Spanish") + _row("b", "Got it", "assistant")
    (logs / "parent.jsonl").write_text(old + _row("c", "Not committed"), encoding="utf-8")
    os.utime(logs / "parent.jsonl", (100, 100))
    manifest.write_text(json.dumps({"parent.jsonl": {"lines": committed}}), encoding="utf-8")
    fork = logs / "fork.jsonl"
    raw = '{"type":"queue-operation"}\n' + old + _row("d", "7 + 5?")
    fork.write_text(raw, encoding="utf-8")
    assert prepare_transcripts(source, out, manifest, 1, pending, include_prior_context=True) == 1
    for name in ("1.jsonl", "1_full.jsonl"):
        rows = (out / name).read_text(encoding="utf-8").splitlines()
        expected = ["Got it", "7 + 5?"] if committed == 1 else ["7 + 5?"]
        assert [json.loads(row)["message"]["content"] for row in rows] == expected
    assert json.loads(pending.read_text(encoding="utf-8"))[fork.name]["lines"] == 4
    assert fork.read_text(encoding="utf-8") == raw
    pending.replace(manifest)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0
    with fork.open("a", encoding="utf-8") as file:
        file.write(_row("e", "Use Spanish"))
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    assert json.loads((out / "1.jsonl").read_text(encoding="utf-8"))["message"]["content"] == "Use Spanish"


@pytest.mark.parametrize(("uid", "text"), [("new", "English"), ("same", "Spanish"), ("", "English")])
def test_fork_requires_matching_identity_and_content(tmp_path: Path, uid: str, text: str) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "parent.jsonl").write_text(_row("same", "English"), encoding="utf-8")
    os.utime(logs / "parent.jsonl", (100, 100))
    (logs / "fork.jsonl").write_text(_row(uid, text), encoding="utf-8")
    manifest = tmp_path / "manifest"
    manifest.write_text(json.dumps({"parent.jsonl": {"lines": 1}}), encoding="utf-8")
    source = ClaudeDesktopTranscriptSource(logs, cowork_roots=[])
    assert prepare_transcripts(source, tmp_path / "out", manifest, 1, tmp_path / "pending") == 1
    assert json.loads((tmp_path / "out/1.jsonl").read_text(encoding="utf-8"))["message"]["content"] == text


def test_fork_copied_before_first_new_turn_advances_its_own_cursor(tmp_path: Path) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    source = ClaudeDesktopTranscriptSource(logs, cowork_roots=[])
    out, manifest, pending = tmp_path / "out", tmp_path / "manifest", tmp_path / "pending"
    old = _row("a", "English") + _row("b", "OK", "assistant")
    (logs / "parent.jsonl").write_text(old, encoding="utf-8")
    os.utime(logs / "parent.jsonl", (100, 100))
    fork = logs / "fork.jsonl"
    fork.write_text('{"type":"queue-operation"}\n' + old, encoding="utf-8")
    manifest.write_text(json.dumps({"parent.jsonl": {"lines": 2}, "fork.jsonl": {"lines": 1}}), encoding="utf-8")
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0
    assert json.loads(pending.read_text(encoding="utf-8"))["fork.jsonl"]["lines"] == 3
    pending.replace(manifest)
    with fork.open("a", encoding="utf-8") as file:
        file.write(_row("c", "French"))
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    assert json.loads((out / "1.jsonl").read_text(encoding="utf-8"))["message"]["content"] == "French"


def test_uncommitted_parent_is_not_evidence_of_a_processed_fork(tmp_path: Path) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    source = ClaudeDesktopTranscriptSource(logs, cowork_roots=[])
    (logs / "parent.jsonl").write_text(_row("a", "English"), encoding="utf-8")
    os.utime(logs / "parent.jsonl", (100, 100))
    (logs / "fork.jsonl").write_text(_row("a", "English") + _row("b", "Next"), encoding="utf-8")
    manifest = tmp_path / "manifest"
    manifest.write_text(json.dumps({"parent.jsonl": {"lines": 0}}), encoding="utf-8")
    out = tmp_path / "out"
    assert prepare_transcripts(source, out, manifest, 1, tmp_path / "pending") == 1
    assert len((out / "1.jsonl").read_text(encoding="utf-8").splitlines()) == 2
