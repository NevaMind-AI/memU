"""Pi /tree keeps abandoned turns in the same JSONL file."""

from __future__ import annotations

import json
from pathlib import Path

from memu.hosts.bridging.transcripts import prepare_transcripts
from memu.hosts.pi.sessions import PiTranscriptSource


def _row(uid: str, parent: str | None, role: str = "user") -> str:
    message = {"role": role, "content": [{"type": "text", "text": uid}]}
    return json.dumps({"type": "message", "id": uid, "parentId": parent, "message": message})


def test_tree_filters_both_tracks_and_preserves_line_cursor(tmp_path: Path) -> None:
    root = tmp_path / "sessions"
    root.mkdir()
    session = root / "pi.jsonl"
    rows = [
        '{"type":"session","version":3,"id":"pi"}',
        _row("Spanish", None),
        _row("reply", "Spanish", "assistant"),
        _row("English", "reply"),
        _row("discarded", "English", "toolResult"),
        '{"type":"compaction","id":"c","parentId":"discarded","summary":"old summary"}',
        '{"type":"branch_summary","id":"s","parentId":"reply","summary":"branch"}',
        _row("math", "s"),
    ]
    session.write_text("\n".join(rows) + "\n", encoding="utf-8")
    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"pi.jsonl":{"lines":3}}', encoding="utf-8")
    out, pending = tmp_path / "out", tmp_path / "pending"
    source = PiTranscriptSource(root)
    assert prepare_transcripts(source, out, manifest, 10, pending, include_prior_context=True) == 1
    for name in ("1.jsonl", "1_full.jsonl"):
        assert json.loads((out / name).read_text())["message"]["content"][0]["text"] == "math"
    metadata = (out / ".windows.json").read_text()
    assert "Spanish" in metadata and "old summary" not in metadata
    assert json.loads(pending.read_text())[session.name]["lines"] == len(rows)
    pending.replace(manifest)
    assert prepare_transcripts(source, out, manifest, 10, pending) == 0


def test_tree_returns_to_earlier_branch_and_can_restart_at_root(tmp_path: Path) -> None:
    path = tmp_path / "pi.jsonl"
    rows = [_row("root", None), _row("a", "root"), _row("b", "root"), _row("back", "a")]
    path.write_text("\n".join(rows), encoding="utf-8")
    source = PiTranscriptSource(tmp_path)
    read = source.read_incremental(path, {"lines": 3})
    assert read.prior_records == tuple(rows[:2])
    assert read.records == [rows[-1]]
    path.write_text("\n".join([*rows, _row("new", None)]), encoding="utf-8")
    fresh = source.read_incremental(path, None)
    assert fresh.total_lines == 5
    assert [r for r in fresh.records if '"message"' in r] == [_row("new", None)]


def test_incomplete_links_keep_original_records(tmp_path: Path) -> None:
    path = tmp_path / "pi.jsonl"
    rows = [_row("root", None), _row("orphan", "missing"), _row("last", "root")]
    path.write_text("\n".join(rows), encoding="utf-8")
    assert PiTranscriptSource(tmp_path).read_incremental(path, None).records == rows
