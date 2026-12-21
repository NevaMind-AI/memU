"""Hermes keeps the original rows and reinserts protected turns on compaction."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from memu.hosts.bridging.transcripts import prepare_transcripts
from memu.hosts.hermes.sessions import HermesTranscriptSource

_SUMMARY = (
    "[CONTEXT COMPACTION — REFERENCE ONLY] Earlier turns were compacted into the summary below.\n"
    "Use Spanish.\n\n--- END OF CONTEXT SUMMARY — respond to the message below, not the summary above ---"
)


def _session(tmp_path: Path, rows: list[tuple[str, str, float, int]]) -> HermesTranscriptSource:
    db = tmp_path / "state.db"
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(
            "CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT DEFAULT 'a', role TEXT, "
            "content TEXT, tool_call_id TEXT, tool_calls TEXT, tool_name TEXT, timestamp REAL, compacted INTEGER)"
        )
        conn.executemany("INSERT INTO messages(role, content, timestamp, compacted) VALUES (?, ?, ?, ?)", rows)
    return HermesTranscriptSource(db)


def test_compaction_does_not_replay_committed_history(tmp_path: Path) -> None:
    source = _session(
        tmp_path,
        [
            ("user", "Use Spanish.", 1, 1),
            ("assistant", "OK", 2, 1),
            ("tool", "old result", 3, 1),
            ("user", "Use Spanish.", 1, 0),
            ("assistant", _SUMMARY, 4, 0),
            ("tool", "old result", 3, 0),
            ("user", "What is 7+5?", 5, 0),
        ],
    )
    out, manifest, pending = tmp_path / "out", tmp_path / "manifest", tmp_path / "pending"
    manifest.write_text('{"a":{"lines":3}}', encoding="utf-8")
    assert prepare_transcripts(source, out, manifest, 10, pending) == 1
    for name in ("1.jsonl", "1_full.jsonl"):
        assert json.loads((out / name).read_text())["content"] == "What is 7+5?"
    assert json.loads(pending.read_text())["a"]["lines"] == 7
    pending.replace(manifest)
    assert prepare_transcripts(source, out, manifest, 10, pending) == 0


def test_first_scan_keeps_originals_and_real_repeats_across_compactions(tmp_path: Path) -> None:
    source = _session(
        tmp_path,
        [
            ("user", "Spanish", 1, 1),
            ("user", "English", 2, 1),
            ("user", "Spanish", 1, 1),
            ("assistant", _SUMMARY, 3, 1),
            ("user", "Spanish", 1, 0),
            ("assistant", _SUMMARY, 4, 0),
            ("user", "Spanish", 5, 0),
            ("user", "new", 5, 0),
        ],
    )
    records = source.read_records(tmp_path / "a")
    assert len(records) == 8
    assert [json.loads(r)["content"] for r in records if r != "{}"] == ["Spanish", "English", "Spanish", "new"]


def test_compaction_preserves_new_input_attached_to_handoff(tmp_path: Path) -> None:
    source = _session(
        tmp_path,
        [
            ("user", "old", 1, 1),
            ("user", _SUMMARY + "\n\nSwitch to English.", 2, 0),
        ],
    )
    read = source.read_incremental(tmp_path / "a", {"lines": 1})
    assert json.loads(read.records[read.new_start])["content"] == "Switch to English."


def test_live_compaction_restamps_protected_head_in_one_batch(tmp_path: Path) -> None:
    source = _session(
        tmp_path,
        [
            ("user", "Spanish", 1, 1),
            ("assistant", "OK", 2, 1),
            ("user", "Spanish", 3, 0),
            ("assistant", _SUMMARY, 3, 0),
            ("user", "Spanish", 4, 0),
        ],
    )
    records = source.read_records(tmp_path / "a")
    assert records[2:4] == ["{}", "{}"]
    assert json.loads(records[-1])["content"] == "Spanish"


def test_restamped_tail_matches_archived_suffix_without_dropping_fresh_turn(tmp_path: Path) -> None:
    stamps = [1730000000.0]
    for _ in range(4):
        stamps.append(stamps[-1] + 1e-6)
    source = _session(
        tmp_path,
        [
            ("user", "first", 1, 1),
            ("assistant", "reply", 2, 1),
            ("user", "Spanish", 3, 1),
            ("assistant", "OK. ", 4, 1),
            ("user", "first", stamps[0], 0),
            ("assistant", _SUMMARY, stamps[1], 0),
            ("user", "Spanish", stamps[2], 0),
            ("assistant", "OK.", stamps[3], 0),
            ("user", "Spanish", stamps[4], 0),
        ],
    )
    records = source.read_records(tmp_path / "a")
    assert records[4:8] == ["{}"] * 4
    assert json.loads(records[-1])["content"] == "Spanish"


def test_merged_summary_preserves_unseen_tail_message(tmp_path: Path) -> None:
    merged = (
        "[PRIOR CONTEXT — for reference only; not a new message]\n"
        "actual request\n\n[END OF PRIOR CONTEXT — COMPACTION SUMMARY BELOW]\n\n" + _SUMMARY
    )
    source = _session(tmp_path, [("user", "first", 1, 1), ("user", merged, 2, 0)])
    assert json.loads(source.read_records(tmp_path / "a")[1])["content"] == "actual request"


def test_compaction_only_advances_cursor_without_emitting_jobs(tmp_path: Path) -> None:
    source = _session(
        tmp_path,
        [
            ("user", "English", 10, 1),
            ("user", "English", 10, 0),
            ("assistant", _SUMMARY, 11, 0),
        ],
    )
    manifest, pending = tmp_path / "manifest", tmp_path / "pending"
    manifest.write_text('{"a":{"lines":1}}', encoding="utf-8")
    assert prepare_transcripts(source, tmp_path / "out", manifest, 10, pending) == 0
    assert json.loads(pending.read_text())["a"]["lines"] == 3


def test_unverified_messages_survive_compaction(tmp_path: Path) -> None:
    source = _session(
        tmp_path,
        [
            ("user", "Spanish", 10, 1),
            ("user", "English", 10, 0),
            ("assistant", "Spanish", 10, 0),
            ("user", "[CONTEXT COMPACTION — REFERENCE ONLY] Explain this label", 12, 0),
        ],
    )
    assert all(json.loads(row)["content"] for row in source.read_records(tmp_path / "a"))
