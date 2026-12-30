"""Budgeted windowing, compaction/turn splitting, and short-session coalescing tests."""

from __future__ import annotations

import json
import os
import pathlib
from typing import Any

import pytest

from memu.hosts.base import TranscriptSource
from memu.hosts.bridging.instructions import MEMORY_JOB_TEMPLATE, SKILL_JOB_TEMPLATE, prepare_instruction_jobs
from memu.hosts.bridging.transcripts import prepare_transcripts
from memu.hosts.claude_code.desktop_sessions import ClaudeDesktopTranscriptSource
from memu.hosts.claude_code.sessions import ClaudeCodeTranscriptSource
from memu.hosts.codex.sessions import CodexTranscriptSource
from memu.hosts.pi.sessions import PiTranscriptSource


def _j(entry: dict[str, Any]) -> str:
    return json.dumps(entry, ensure_ascii=False)


def _pi_user(text: str, *, ts: str = "2026-10-13T01:00:00Z") -> dict[str, Any]:
    return {
        "type": "message",
        "timestamp": ts,
        "message": {"role": "user", "content": [{"type": "text", "text": text}]},
    }


def _pi_assistant(text: str, *, tool_cmd: str | None = None, ts: str = "2026-10-13T01:00:05Z") -> dict[str, Any]:
    blocks: list[dict[str, Any]] = [{"type": "text", "text": text}]
    if tool_cmd is not None:
        blocks.append({"type": "toolCall", "id": "t1", "name": "bash", "arguments": {"command": tool_cmd}})
    return {
        "type": "message",
        "timestamp": ts,
        "message": {"role": "assistant", "content": blocks},
    }


def test_split_prefers_compaction_then_turn_boundaries_and_rolls_prior_context(tmp_path: pathlib.Path) -> None:
    root = tmp_path / "sessions"
    session = root / "--proj--" / "2026-10-13T01-00-00-000Z_s1.jsonl"
    session.parent.mkdir(parents=True)

    records: list[dict[str, Any]] = [
        {"type": "session", "id": "s1", "cwd": "/lab/demo"},
        _pi_user("Turn 1 topic A: " + ("A" * 160), ts="2026-10-13T01:00:00Z"),
        _pi_assistant("Answer 1 topic A: " + ("a" * 160), ts="2026-10-13T01:00:10Z"),
        {"type": "compaction", "id": "cmp1", "summary": "Discussed topic A constraints."},
        _pi_user("Turn 2 topic B: " + ("B" * 160), ts="2026-10-13T01:01:00Z"),
        _pi_assistant("Answer 2 topic B: " + ("b" * 160), ts="2026-10-13T01:01:10Z"),
        _pi_user("Turn 3 topic B follow-up: " + ("C" * 160), ts="2026-10-13T01:02:00Z"),
        _pi_assistant("Answer 3 topic B follow-up: " + ("c" * 160), ts="2026-10-13T01:02:10Z"),
    ]
    session.write_text("\n".join(_j(r) for r in records) + "\n", encoding="utf-8")

    out = tmp_path / "out"
    count = prepare_transcripts(
        PiTranscriptSource(root),
        out,
        tmp_path / "manifest.json",
        10,
        tmp_path / "pending.json",
        memory_budget_bytes=620,
        skill_budget_bytes=620,
        include_prior_context=True,
    )
    assert count == 3

    w1 = [json.loads(line) for line in (out / "1.jsonl").read_text(encoding="utf-8").splitlines()]
    w2 = [json.loads(line) for line in (out / "2.jsonl").read_text(encoding="utf-8").splitlines()]
    w3 = [json.loads(line) for line in (out / "3.jsonl").read_text(encoding="utf-8").splitlines()]

    assert w1[0]["memu_boundary"] == "window_start"
    assert w1[0]["part"] == "1/3"
    assert w1[0]["cwd"] == "/lab/demo"
    assert [row["message"]["content"][0]["text"][:6] for row in w1[1:]] == ["Turn 1", "Answer"]

    # Window 2 starts cleanly at the compaction boundary; transcripts stay pure delta while prior context
    # is attached into .windows.json and surfaced read-only in generated job instructions.
    assert w2[0]["memu_boundary"] == "window_start" and w2[0]["part"] == "2/3"
    assert [row["message"]["content"][0]["text"][:6] for row in w2[1:]] == ["Turn 2", "Answer"]

    # Window 3 cuts on Turn 3 boundary
    assert w3[0]["memu_boundary"] == "window_start" and w3[0]["part"] == "3/3"
    assert [row["message"]["content"][0]["text"][:6] for row in w3[1:]] == ["Turn 3", "Answer"]

    meta = json.loads((out / ".windows.json").read_text(encoding="utf-8"))
    p2 = json.loads(meta["2"][0]["prior_context"])
    p3 = json.loads(meta["3"][0]["prior_context"])
    assert p2["memu_boundary"] == "prior_context_readonly"
    assert p2["compaction_summary"] == "Discussed topic A constraints."
    assert p3["memu_boundary"] == "prior_context_readonly"
    assert "Turn 2 topic B" in json.dumps(p3["recent_turns"])

    job_dir = tmp_path / "jobs"
    prepare_instruction_jobs(job_dir, out, tmp_path / "mem", tmp_path / "skill", tmp_path / "rlog", count)
    job2 = (job_dir / "2.txt").read_text(encoding="utf-8")
    assert "## Read-only prior context" in job2
    assert "Discussed topic A constraints." in job2


def test_single_oversized_turn_falls_back_to_record_cuts_and_resumes_across_partial_cycles(
    tmp_path: pathlib.Path,
) -> None:
    root = tmp_path / "sessions"
    proj = root / "--proj--"
    proj.mkdir(parents=True)
    old_session = proj / "2026-10-13T01-00-00-000Z_old.jsonl"
    old_records = [
        _pi_user("U0: " + ("x" * 180)),
        _pi_assistant("A1: " + ("y" * 180), tool_cmd="echo 1"),
        _pi_assistant("A2: " + ("z" * 180), tool_cmd="echo 2"),
        _pi_assistant("A3: " + ("w" * 180), tool_cmd="echo 3"),
    ]
    old_session.write_text("\n".join(_j(r) for r in old_records) + "\n", encoding="utf-8")
    os.utime(old_session, (1000, 1000))

    manifest_path = tmp_path / "manifest.json"
    pending_path = tmp_path / "pending.json"
    out = tmp_path / "out"
    source = PiTranscriptSource(root)

    # First cycle: max_jobs=2 takes windows 1 and 2 of old_session, staging partial=True cursor
    count1 = prepare_transcripts(
        source,
        out,
        manifest_path,
        2,
        pending_path,
        memory_budget_bytes=320,
        skill_budget_bytes=450,
    )
    assert count1 == 2
    pending1 = json.loads(pending_path.read_text(encoding="utf-8"))
    old_key = source.key(old_session)
    assert pending1[old_key]["lines"] == 2
    assert pending1[old_key]["partial"] is True
    windows_meta = json.loads((out / ".windows.json").read_text(encoding="utf-8"))
    assert windows_meta["1"][0]["end_line"] == 1
    assert windows_meta["2"][0]["end_line"] == 2

    # Commit cycle 1 and add an already-seen newer session ahead of old_session
    newer_session = proj / "2026-10-13T02-00-00-000Z_new.jsonl"
    newer_session.write_text(_j(_pi_user("newer done")) + "\n", encoding="utf-8")
    os.utime(newer_session, (3000, 3000))
    pending1[source.key(newer_session)] = {"lines": 1, "last_timestamp": None}
    manifest_path.write_text(json.dumps(pending1), encoding="utf-8")

    # Second cycle: unchanged newer_session triggers region stop, but partial=True resumes old_session!
    count2 = prepare_transcripts(
        source,
        out,
        manifest_path,
        10,
        pending_path,
        memory_budget_bytes=320,
        skill_budget_bytes=450,
    )
    assert count2 == 2
    pending2 = json.loads(pending_path.read_text(encoding="utf-8"))
    assert pending2[old_key]["lines"] == 4
    assert "partial" not in pending2[old_key]

    # Third cycle: everything is spent, .windows.json cleaned
    assert prepare_transcripts(source, out, manifest_path.__class__(pending_path), 10, pending_path) == 0
    assert not (out / ".windows.json").exists()


def test_coalesce_small_sessions_adds_boundaries_while_isolating_large_windows(tmp_path: pathlib.Path) -> None:
    root = tmp_path / "sessions"
    proj = root / "--proj--"
    proj.mkdir(parents=True)

    # 3 small sessions + 1 large multi-window session (oldest -> newest)
    large = proj / "2026-10-13T01-00-00-000Z_large.jsonl"
    large.write_text(
        "\n".join([
            _j(_pi_user("Large U1: " + ("L" * 350))),
            _j(_pi_assistant("Large A1: " + ("l" * 350))),
            _j(_pi_user("Large U2: " + ("M" * 350))),
        ])
        + "\n",
        encoding="utf-8",
    )
    os.utime(large, (1000, 1000))

    for idx in range(1, 4):
        small = proj / f"2026-10-13T02-0{idx}-00-000Z_small{idx}.jsonl"
        small.write_text(
            _j({"type": "session", "id": f"small{idx}", "cwd": f"/proj/{idx}"})
            + "\n"
            + _j(_pi_user(f"Small topic {idx}", ts=f"2026-10-13T02:0{idx}:00Z"))
            + "\n",
            encoding="utf-8",
        )
        os.utime(small, (2000 + idx * 100, 2000 + idx * 100))

    out = tmp_path / "out"
    count = prepare_transcripts(
        PiTranscriptSource(root),
        out,
        tmp_path / "manifest.json",
        10,
        tmp_path / "pending.json",
        memory_budget_bytes=1200,
        skill_budget_bytes=1200,
        coalesce_small_sessions=True,
    )
    # 2 isolated windows from `large` + 1 coalesced file holding all 3 small sessions = 3 outputs!
    assert count == 3

    coalesced = [json.loads(line) for line in (out / "3.jsonl").read_text(encoding="utf-8").splitlines()]
    markers = [row for row in coalesced if row.get("memu_boundary") == "session_start"]
    assert [m["segment"] for m in markers] == ["1/3", "2/3", "3/3"]
    assert [m["cwd"] for m in markers] == ["/proj/1", "/proj/2", "/proj/3"]
    assert [m["session_id"] for m in markers] == ["small1", "small2", "small3"]


def _codex_message(text: str, timestamp: str | None, role: str = "user") -> str:
    return _j({
        "type": "response_item",
        "timestamp": timestamp,
        "payload": {
            "type": "message",
            "role": role,
            "content": [{"type": "input_text" if role == "user" else "output_text", "text": text}],
        },
    })


def test_coalesced_memory_orders_user_turns_without_reordering_skills(tmp_path: pathlib.Path) -> None:
    root = tmp_path / "logs"
    root.mkdir()
    a, b = root / "a.jsonl", root / "b.jsonl"
    out, manifest, pending = tmp_path / "out", tmp_path / "manifest", tmp_path / "pending"
    source = CodexTranscriptSource(root)
    for first, second, expected in [
        ("10:00:00+08:00", "02:05:00Z", ["Spanish", "OK", "English", "12 + 3?", "7 + 5?"]),
        ("02:05:00Z", "10:00:00+08:00", ["English", "Spanish", "OK", "12 + 3?", "7 + 5?"]),
    ]:
        # The last activity in each session stays fixed while the two preferences switch order.
        a.write_text(
            _codex_message("Spanish", f"2026-06-01T{first}")
            + "\n"
            + _codex_message("OK", "2026-06-01T02:06:00Z", "assistant")
            + "\n"
            + _codex_message("7 + 5?", "2026-06-01T02:10:00Z")
            + "\n",
            encoding="utf-8",
        )
        b.write_text(
            _codex_message("English", f"2026-06-01T{second}")
            + "\n"
            + _codex_message("12 + 3?", "2026-06-01T02:08:00Z")
            + "\n",
            encoding="utf-8",
        )
        os.utime(a, (200, 200))
        os.utime(b, (100, 100))
        assert prepare_transcripts(source, out, manifest, 10, pending, coalesce_small_sessions=True) == 1
        rows = [json.loads(line) for line in (out / "1.jsonl").read_text(encoding="utf-8").splitlines()]
        owners = {"Spanish": "a", "OK": "a", "7 + 5?": "a", "English": "b", "12 + 3?": "b"}
        active = None
        for row in rows:
            if "memu_boundary" in row:
                active = row["session_id"]
                assert row["key"] == f"{active}.jsonl"
                assert row["segment"] == ("1/2" if active == "b" else "2/2")
            else:
                assert owners[row["payload"]["content"][0]["text"]] == active
        messages = [row for row in rows if "payload" in row]
        assert [row["payload"]["content"][0]["text"] for row in messages] == expected
        assert all("timestamp" not in row for row in messages)
        skill = [json.loads(line) for line in (out / "1_full.jsonl").read_text(encoding="utf-8").splitlines()]
        assert [row["payload"]["content"][0]["text"] for row in skill if "payload" in row] == [
            "English",
            "12 + 3?",
            "Spanish",
            "OK",
            "7 + 5?",
        ]
        cursors = json.loads(pending.read_text(encoding="utf-8"))
        assert {key: value["lines"] for key, value in cursors.items()} == {"a.jsonl": 3, "b.jsonl": 2}
    pending.replace(manifest)
    assert prepare_transcripts(source, out, manifest, 10, pending, coalesce_small_sessions=True) == 0


@pytest.mark.parametrize("stamp", [None, "unknown", "2026-06-01T02:01:00", "2026-06-01T02:21:00Z"])
def test_coalesced_memory_preserves_grouping_when_turn_order_is_unreliable(
    tmp_path: pathlib.Path, stamp: str | None
) -> None:
    root = tmp_path / "logs"
    root.mkdir()
    a, b = root / "a.jsonl", root / "b.jsonl"
    a.write_text(
        _j({"type": "session_meta", "timestamp": "2026-06-01T02:00:00Z"})
        + "\n"
        + _codex_message("A1", stamp)
        + "\n"
        + _codex_message("A2", "2026-06-01T02:20:00Z")
        + "\n",
        encoding="utf-8",
    )
    b.write_text(_codex_message("B1", "2026-06-01T02:10:00Z") + "\n", encoding="utf-8")
    os.utime(a, (200, 200))
    os.utime(b, (100, 100))
    out = tmp_path / "out"
    assert (
        prepare_transcripts(
            CodexTranscriptSource(root),
            out,
            tmp_path / "manifest",
            10,
            tmp_path / "pending",
            coalesce_small_sessions=True,
        )
        == 1
    )
    assert (out / "1.jsonl").read_bytes() == (out / "1_full.jsonl").read_bytes()


def test_streamed_skip_read_and_zero_turn_compaction_gate(tmp_path: pathlib.Path) -> None:
    root = tmp_path / "sessions"
    proj = root / "--proj--"
    proj.mkdir(parents=True)
    session = proj / "2026-10-13T01-00-00-000Z_s1.jsonl"
    initial = [
        _pi_user("Discuss plan A vs B"),
        _pi_assistant("Plan A details"),
        {"type": "compaction", "id": "cmp1", "summary": "Compared Plan A and Plan B."},
    ]
    session.write_text("\n".join(_j(r) for r in initial) + "\n", encoding="utf-8")

    manifest_path = tmp_path / "manifest.json"
    pending_path = tmp_path / "pending.json"
    out = tmp_path / "out"
    source = PiTranscriptSource(root)

    # Mark first two turns committed
    manifest_path.write_text(json.dumps({source.key(session): {"lines": 2}}), encoding="utf-8")

    # Only a compaction summary landed since cursor -> 0 mineable jobs (#878), cursor advances to 3!
    assert (
        prepare_transcripts(
            source,
            out,
            manifest_path,
            10,
            pending_path,
            include_prior_context=True,
        )
        == 0
    )
    manifest_path.write_text(pending_path.read_text(encoding="utf-8"), encoding="utf-8")
    assert json.loads(manifest_path.read_text(encoding="utf-8"))[source.key(session)]["lines"] == 3

    # Verify streaming skip path was used when resuming
    with session.open("a", encoding="utf-8") as handle:
        handle.write(_j(_pi_user("Let's go with Plan B!")) + "\n")

    read = source.read_incremental(session, {"lines": 3})
    assert read.offset == 3
    assert len(read.records) == 1
    assert read.prior_compaction_summary == "Compared Plan A and Plan B."

    assert prepare_transcripts(source, out, manifest_path, 10, pending_path, include_prior_context=True) == 1
    rows = [json.loads(line) for line in (out / "1.jsonl").read_text(encoding="utf-8").splitlines()]
    # Output transcript remains strictly the new turn only!
    assert len(rows) == 1
    assert "Let's go with Plan B!" in json.dumps(rows[0])

    meta = json.loads((out / ".windows.json").read_text(encoding="utf-8"))
    prior = json.loads(meta["1"][0]["prior_context"])
    assert prior["memu_boundary"] == "prior_context_readonly"
    assert prior["compaction_summary"] == "Compared Plan A and Plan B."
    assert "Plan A details" in json.dumps(prior["recent_turns"])


def test_claude_compaction_boundary_and_desktop_delegation(tmp_path: pathlib.Path) -> None:
    claude = ClaudeCodeTranscriptSource(tmp_path)
    boundary = _j({"type": "system", "subtype": "compact_boundary"})
    summary = _j({
        "type": "user",
        "isCompactSummary": True,
        "message": {"role": "user", "content": [{"type": "text", "text": "Summary of phase 1"}]},
    })
    assert claude.is_compaction_boundary(boundary) is True
    assert claude.compaction_summary(boundary) == ""
    assert claude.compaction_summary(summary) == "Summary of phase 1"

    desktop = ClaudeDesktopTranscriptSource(tmp_path, [])
    assert desktop.compaction_summary(summary) == "Summary of phase 1"
    assert desktop.project_track(
        _j({
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": [{"type": "thinking", "thinking": "x"}, {"type": "text", "text": "hi"}],
            },
        }),
        "memory",
    ) == _j({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "hi"}]}})


def test_templates_document_boundary_markers() -> None:
    assert "prior_context_readonly" in MEMORY_JOB_TEMPLATE
    assert "session_start" in MEMORY_JOB_TEMPLATE
    assert "window_start" in MEMORY_JOB_TEMPLATE
    assert "prior_context_readonly" in SKILL_JOB_TEMPLATE
    assert "session_start" in SKILL_JOB_TEMPLATE


def test_custom_read_records_subclass_keeps_base_read_incremental(tmp_path: pathlib.Path) -> None:
    class _MemSource(TranscriptSource):
        name = "mem"

        def root(self) -> pathlib.Path:
            return tmp_path

        def classify(self, record: str) -> Any:
            from memu.hosts.base import RecordKind

            return RecordKind.MESSAGE

        def read_records(self, path: pathlib.Path) -> list[str]:
            del path
            return [_j({"role": "user", "content": "one"}), _j({"role": "user", "content": "two"})]

    read = _MemSource().read_incremental(tmp_path / "x.jsonl", {"lines": 1})
    assert read.offset == 0
    assert len(read.records) == 2
    assert read.new_start == 1
