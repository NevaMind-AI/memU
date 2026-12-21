"""Claude Code can append a new branch to the same JSONL file."""

import json
from pathlib import Path

import pytest

from memu.hosts.bridging.transcripts import prepare_transcripts
from memu.hosts.claude_code.desktop_sessions import ClaudeDesktopTranscriptSource


def _row(uid: str, parent: str | None, text: str, role: str = "user") -> str:
    return json.dumps({"type": role, "uuid": uid, "parentUuid": parent, "message": {"role": role, "content": text}})


@pytest.mark.parametrize("start", [0, 2, 5])
def test_resume_at_earlier_reply_skips_abandoned_turns(tmp_path: Path, start: int) -> None:
    source = ClaudeDesktopTranscriptSource(tmp_path / "logs", cowork_roots=[])
    source.root().mkdir()
    session = source.root() / "chat.jsonl"
    rows = [
        _row("a", None, "Use English"),
        _row("b", "a", "OK", "assistant"),
        '{"type":"attachment","uuid":"c","parentUuid":"b"}',
        _row("d", "c", "Use Spanish"),
        _row("e", "d", "Spanish noted", "assistant"),
        '{"type":"last-prompt"}',
        _row("f", "b", "7 + 5?"),
        _row("g", "f", "12", "assistant"),
    ]
    raw = "\n".join(rows) + "\n"
    session.write_text(raw, encoding="utf-8")
    out, manifest, pending = tmp_path / "out", tmp_path / "manifest", tmp_path / "pending"
    manifest.write_text(json.dumps({session.name: {"lines": start}}), encoding="utf-8")
    assert prepare_transcripts(source, out, manifest, 10, pending, include_prior_context=True) == 1
    for name in ("1.jsonl", "1_full.jsonl"):
        lines = (out / name).read_text(encoding="utf-8").splitlines()
        expected = (["Use English", "OK"] if start == 0 else []) + ["7 + 5?", "12"]
        assert [json.loads(line)["message"]["content"] for line in lines] == expected
    assert "Spanish" not in (out / ".windows.json").read_text(encoding="utf-8")
    if start:
        assert "Use English" in (out / ".windows.json").read_text(encoding="utf-8")
    assert session.read_text(encoding="utf-8") == raw
    assert json.loads(pending.read_text(encoding="utf-8"))[session.name]["lines"] == len(rows)
    pending.replace(manifest)
    assert prepare_transcripts(source, out, manifest, 10, pending) == 0
    with session.open("a", encoding="utf-8") as file:
        file.write(_row("h", "g", "Use French") + "\n")
    assert prepare_transcripts(source, out, manifest, 10, pending, include_prior_context=True) == 1
    assert json.loads((out / "1.jsonl").read_text(encoding="utf-8"))["message"]["content"] == "Use French"
    assert "Spanish" not in (out / ".windows.json").read_text(encoding="utf-8")


@pytest.mark.parametrize("parent", [None, "unknown", "d"])
def test_no_proven_rewind_keeps_all_turns(tmp_path: Path, parent: str | None) -> None:
    source = ClaudeDesktopTranscriptSource(tmp_path, cowork_roots=[])
    rows = [
        _row("a", None, "one"),
        _row("b", "a", "ok", "assistant"),
        _row("c", "b", "two"),
        _row("d", "c", "done", "assistant"),
        _row("e", parent, "three"),
    ]
    (tmp_path / "chat.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    assert prepare_transcripts(source, tmp_path / "out", tmp_path / "m", 10, tmp_path / "p") == 1
    assert len((tmp_path / "out/1.jsonl").read_text(encoding="utf-8").splitlines()) == 5


def test_rewind_beyond_prior_ring_and_repeated_resumes(tmp_path: Path) -> None:
    root = tmp_path / "logs"
    root.mkdir()
    source = ClaudeDesktopTranscriptSource(root, cowork_roots=[])
    rows = [_row("a", None, "Use English"), _row("b", "a", "OK", "assistant")]
    for i in range(12):
        rows += [
            _row(f"u{i}", f"r{i - 1}" if i else "b", "Old context"),
            _row(f"r{i}", f"u{i}", "Noted", "assistant"),
        ]
    manifest = tmp_path / "m"
    manifest.write_text(json.dumps({"chat.jsonl": {"lines": len(rows)}}), encoding="utf-8")
    rows += [
        _row("c", "r11", "Use Spanish"),
        _row("d", "c", "OK", "assistant"),
        _row("e", "b", "New context"),
        _row("f", "e", "OK", "assistant"),
        _row("g", "f", "Discard"),
        _row("h", "g", "OK", "assistant"),
        _row("i", "f", "Use French"),
    ]
    (root / "chat.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    out = tmp_path / "out"
    assert prepare_transcripts(source, out, manifest, 10, tmp_path / "p", include_prior_context=True) == 1
    lines = (out / "1.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["message"]["content"] for line in lines] == ["New context", "OK", "Use French"]
    assert "Old context" not in (out / ".windows.json").read_text(encoding="utf-8")


def test_tool_results_do_not_trigger_rewinds(tmp_path: Path) -> None:
    source = ClaudeDesktopTranscriptSource(tmp_path, cowork_roots=[])
    rows = [
        _row("a", None, "one"),
        _row("b", "a", "ok", "assistant"),
        _row("c", "b", "two"),
        '{"type":"user","uuid":"d","parentUuid":"b","message":{"role":"user","content":[{"type":"tool_result","content":"done"}]}}',
    ]
    (tmp_path / "chat.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    assert prepare_transcripts(source, tmp_path / "out", tmp_path / "m", 10, tmp_path / "p") == 1
    assert len((tmp_path / "out/1.jsonl").read_text(encoding="utf-8").splitlines()) == 3
