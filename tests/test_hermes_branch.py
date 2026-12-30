"""Hermes /branch copies earlier messages into a separate SQLite session."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from memu.hosts.bridging.transcripts import prepare_transcripts
from memu.hosts.hermes.sessions import HermesTranscriptSource


def _branch(tmp_path: Path) -> Path:
    db = tmp_path / "state.db"
    with sqlite3.connect(db) as conn:
        conn.executescript("""
            CREATE TABLE sessions (id TEXT PRIMARY KEY, parent_session_id TEXT, model_config TEXT,
                                   started_at REAL, ended_at REAL, end_reason TEXT);
            CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT,
                                   timestamp REAL, tool_calls TEXT, tool_name TEXT, tool_call_id TEXT);
            INSERT INTO sessions VALUES ('parent', NULL, NULL, 1, 4, 'tui_shutdown'),
                                        ('child', 'parent', '{"_branched_from":"parent"}', 10, NULL, NULL);
            INSERT INTO messages (session_id, role, content, timestamp) VALUES
                ('parent', 'user', 'Write in Spanish', 1),
                ('parent', 'tool', 'old tool output', 2),
                ('parent', 'assistant', 'OK', 3);
            INSERT INTO messages (session_id, role, content, timestamp)
                SELECT 'child', role, content, timestamp FROM messages ORDER BY id;
        """)
    return db


def _prepare(db: Path, lines: int = 3) -> list[str]:
    root = db.parent
    manifest = root / "manifest"
    if not manifest.exists():
        manifest.write_text(json.dumps({"parent": {"lines": lines}}), encoding="utf-8")
    count = prepare_transcripts(
        HermesTranscriptSource(db), root / "out", manifest, 10, root / "pending", skip_sessions=["parent"]
    )
    if not count:
        return []
    assert count == 1
    return [json.loads(line)["content"] for line in (root / "out/1_full.jsonl").read_text().splitlines()]


def test_branch_skips_committed_history_and_keeps_offsets(tmp_path: Path) -> None:
    db = _branch(tmp_path)
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES ('child','user','7+5?',11)")
    assert _prepare(db) == ["7+5?"]
    assert json.loads((tmp_path / "out/1.jsonl").read_text())["content"] == "7+5?"
    pending = tmp_path / "pending"
    assert json.loads(pending.read_text())["child"]["lines"] == 4
    pending.replace(tmp_path / "manifest")
    assert _prepare(db) == []
    with sqlite3.connect(db) as conn:
        conn.execute(
            "INSERT INTO messages (session_id, role, content, timestamp) VALUES ('child','user','Write in Spanish',12)"
        )
    assert _prepare(db) == ["Write in Spanish"]


def test_copy_only_branch_advances_without_job(tmp_path: Path) -> None:
    db = _branch(tmp_path)
    assert _prepare(db) == []
    assert json.loads((tmp_path / "pending").read_text())["child"]["lines"] == 3


def test_only_committed_parent_rows_are_skipped(tmp_path: Path) -> None:
    db = _branch(tmp_path)
    assert _prepare(db, lines=1) == ["old tool output", "OK"]


@pytest.mark.parametrize("config", [None, "broken", "[]", '{"_branched_from":"other"}'])
def test_parent_link_alone_does_not_prove_a_branch(tmp_path: Path, config: str | None) -> None:
    db = _branch(tmp_path)
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE sessions SET model_config=? WHERE id='child'", (config,))
    assert _prepare(db) == ["Write in Spanish", "old tool output", "OK"]


def test_legacy_branch_with_parent_end_marker(tmp_path: Path) -> None:
    db = _branch(tmp_path)
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE sessions SET model_config=NULL WHERE id='child'")
        conn.execute("UPDATE sessions SET end_reason='branched' WHERE id='parent'")
    assert _prepare(db) == []


@pytest.mark.parametrize("change", ["timestamp=11", "content='Write in French'", "role='assistant'"])
def test_stop_at_first_unverified_row(tmp_path: Path, change: str) -> None:
    db = _branch(tmp_path)
    with sqlite3.connect(db) as conn:
        conn.execute(f"UPDATE messages SET {change} WHERE session_id='child' AND role='user'")  # noqa: S608
    assert len(_prepare(db)) == 3


def test_missing_parent_history_is_not_discarded(tmp_path: Path) -> None:
    db = _branch(tmp_path)
    with sqlite3.connect(db) as conn:
        conn.execute("DELETE FROM messages WHERE session_id='parent'")
    assert len(_prepare(db)) == 3


def test_no_parent_cursor_keeps_all_rows(tmp_path: Path) -> None:
    db = _branch(tmp_path)
    (tmp_path / "manifest").write_text('{"other":{"lines":3}}', encoding="utf-8")
    assert _prepare(db) == ["Write in Spanish", "old tool output", "OK"]


def test_restored_history_can_trim_text_and_omit_parent_rows(tmp_path: Path) -> None:
    db = _branch(tmp_path)
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE messages SET content=' Write in Spanish ' WHERE session_id='parent' AND role='user'")
        conn.execute("DELETE FROM messages WHERE session_id='child' AND role='tool'")
    assert _prepare(db) == []
    assert json.loads((tmp_path / "pending").read_text())["child"]["lines"] == 2
