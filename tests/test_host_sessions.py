"""Each host's record seam: does classify() slice its log the way that host writes it?

The fixtures are hand-written
records in each host's real on-disk shape (see the session-location table in ADR
0010); if a host changes its log format, the fixture — not the pipeline — is what
these tests localize the break to.
"""

from __future__ import annotations

import importlib
import json
import os
import pathlib
import sqlite3

import pytest

from memu.hosts.base import RecordKind, TranscriptReadError
from memu.hosts.bridging.transcripts import prepare_transcripts
from memu.hosts.claude_code.sessions import ClaudeCodeTranscriptSource
from memu.hosts.codex.sessions import CodexTranscriptSource
from memu.hosts.cursor.sessions import CursorTranscriptSource
from memu.hosts.cursor.submissions import finish_prompt, record_prompt, record_response
from memu.hosts.hermes.sessions import HermesTranscriptSource, state_db_path
from memu.hosts.openclaw.sessions import OpenClawTranscriptSource
from memu.hosts.pi.sessions import PiTranscriptSource
from memu.hosts.workbuddy.sessions import WorkBuddyTranscriptSource


def _line(entry: dict) -> str:
    return json.dumps(entry)


# ── pi ────────────────────────────────────────────────────────────────────────


def test_pi_classifies_conversation_and_tool_rows() -> None:
    source = PiTranscriptSource()
    user = {"type": "message", "message": {"role": "user", "content": [{"type": "text", "text": "hi"}]}}
    narrated_tool = {
        "type": "message",
        "message": {
            "role": "assistant",
            "content": [{"type": "text", "text": "Running it."}, {"type": "toolCall", "name": "bash"}],
        },
    }
    tool_call = {
        "type": "message",
        "message": {
            "role": "assistant",
            "content": [{"type": "thinking", "thinking": "hmm"}, {"type": "toolCall", "name": "bash"}],
        },
    }
    tool_result = {"type": "message", "message": {"role": "toolResult", "content": []}}
    bash_execution = {"type": "message", "message": {"role": "bashExecution", "command": "pwd"}}

    assert source.classify(_line(user)) is RecordKind.MESSAGE
    assert source.classify(_line(narrated_tool)) is RecordKind.MESSAGE
    assert source.classify(_line(tool_call)) is RecordKind.TOOL
    assert source.classify(_line(tool_result)) is RecordKind.TOOL
    assert source.classify(_line(bash_execution)) is RecordKind.TOOL


def test_pi_drops_v3_metadata_and_thinking_only_rows() -> None:
    source = PiTranscriptSource()
    assert source.classify(_line({"type": "session", "version": 3, "id": "s", "cwd": "/workspace"})) is RecordKind.OTHER
    assert source.classify(_line({"type": "compaction", "summary": "old work"})) is RecordKind.OTHER
    assert (
        source.classify(_line({"type": "message", "message": {"role": "assistant", "content": [{"type": "thinking"}]}}))
        is RecordKind.OTHER
    )
    assert source.classify("not json") is RecordKind.OTHER


def test_pi_discovers_sessions_across_encoded_working_directories(tmp_path: pathlib.Path) -> None:
    older = tmp_path / "--Users-a-one--" / "older.jsonl"
    newer = tmp_path / "--Users-a-two--" / "newer.jsonl"
    older.parent.mkdir()
    newer.parent.mkdir()
    older.write_text("{}\n", encoding="utf-8")
    newer.write_text("{}\n", encoding="utf-8")
    os.utime(older, (1, 1))
    os.utime(newer, (2, 2))
    assert PiTranscriptSource(tmp_path).discover() == [newer, older]


def test_pi_session_id_matches_the_exported_uuid(tmp_path: pathlib.Path) -> None:
    source = PiTranscriptSource(tmp_path)
    transcript = tmp_path / "2026-09-02T10-31-41-043Z_01a061ac-aaf3-7f05-a295-d95115fef655.jsonl"

    assert source.session_id(transcript) == "01a061ac-aaf3-7f05-a295-d95115fef655"


def test_pi_sanitize_removes_runtime_fields_and_preserves_content(tmp_path: pathlib.Path) -> None:
    source = PiTranscriptSource(tmp_path)
    assistant = {
        "id": "record-id",
        "parentId": "parent-id",
        "timestamp": "2026-09-02T12:00:00Z",
        "type": "message",
        "futureRecordField": "preserved",
        "message": {
            "role": "assistant",
            "api": "private-api",
            "provider": "private-provider",
            "model": "private-model",
            "usage": {"input": 1},
            "stopReason": "error",
            "rawStopReason": "private-reason",
            "responseId": "private-response",
            "timestamp": 1788350400000,
            "errorMessage": "private-error",
            "futureMessageField": "preserved",
            "content": [
                {
                    "type": "thinking",
                    "thinking": "reasoning",
                    "thinkingSignature": "private-signature",
                    "futureBlockField": "preserved",
                },
                {"type": "text", "text": "answer"},
            ],
        },
    }
    tool_result = {
        "id": "result-id",
        "parentId": "record-id",
        "timestamp": "2026-09-02T12:00:01Z",
        "type": "message",
        "message": {
            "role": "toolResult",
            "timestamp": 1788350401000,
            "toolCallId": "call-id",
            "toolName": "read",
            "details": {"private": True},
            "isError": False,
            "content": [{"type": "text", "text": "result"}],
        },
    }

    assert json.loads(source.sanitize(tmp_path / "session.jsonl", _line(assistant))) == {
        "type": "message",
        "futureRecordField": "preserved",
        "message": {
            "role": "assistant",
            "futureMessageField": "preserved",
            "content": [
                {"type": "thinking", "thinking": "reasoning", "futureBlockField": "preserved"},
                {"type": "text", "text": "answer"},
            ],
        },
    }
    assert json.loads(source.sanitize(tmp_path / "session.jsonl", _line(tool_result))) == {
        "type": "message",
        "message": {
            "role": "toolResult",
            "toolCallId": "call-id",
            "toolName": "read",
            "isError": False,
            "content": [{"type": "text", "text": "result"}],
        },
    }


def test_pi_prepare_sanitizes_output_without_changing_source_or_cursor(tmp_path: pathlib.Path) -> None:
    root = tmp_path / "sessions"
    session = root / "--workspace--" / "2026-09-02T12-00-00-000Z_session-id.jsonl"
    session.parent.mkdir(parents=True)
    record = {
        "id": "record-id",
        "parentId": "parent-id",
        "timestamp": "2026-09-02T12:00:00Z",
        "type": "message",
        "message": {
            "role": "assistant",
            "provider": "private-provider",
            "usage": {"input": 1},
            "content": [{"type": "text", "text": "answer"}],
        },
    }
    raw = _line(record) + "\n"
    session.write_text(raw, encoding="utf-8")

    out = tmp_path / "prepared"
    pending = tmp_path / "manifest.json.pending"
    assert prepare_transcripts(PiTranscriptSource(root), out, tmp_path / "manifest.json", 10, pending) == 1

    expected = {
        "type": "message",
        "message": {"role": "assistant", "content": [{"type": "text", "text": "answer"}]},
    }
    assert json.loads((out / "1.jsonl").read_text(encoding="utf-8")) == expected
    assert json.loads((out / "1_full.jsonl").read_text(encoding="utf-8")) == expected
    assert session.read_text(encoding="utf-8") == raw
    assert json.loads(pending.read_text(encoding="utf-8")) == {
        "--workspace--/2026-09-02T12-00-00-000Z_session-id.jsonl": {
            "lines": 1,
            "last_timestamp": "2026-09-02T12:00:00Z",
        }
    }


def test_pi_session_dirs_ignore_process_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    # Manual prepare and the later cron/S4U prepare must share one store. Reading
    # PI_CODING_AGENT_DIR / PI_CODING_AGENT_SESSION_DIR would make the install-time
    # process see a custom directory the scheduled task does not inherit.
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(tmp_path / "custom-pi"))
    monkeypatch.setenv("PI_CODING_AGENT_SESSION_DIR", str(tmp_path / "custom-sessions"))
    from memu.hosts.pi import sessions as pi_sessions

    importlib.reload(pi_sessions)
    assert pi_sessions.AGENT_DIR == "~/.pi/agent"
    assert pi_sessions.SESSION_DIR == "~/.pi/agent/sessions"
    assert pi_sessions.PiTranscriptSource().root() == pathlib.Path("~/.pi/agent/sessions").expanduser()


# ── Codex ──────────────────────────────────────────────────────────────────────


def test_codex_classify() -> None:
    source = CodexTranscriptSource()
    assert source.classify(_line({"payload": {"type": "message", "role": "user"}})) is RecordKind.MESSAGE
    assert source.classify(_line({"payload": {"type": "function_call", "name": "shell"}})) is RecordKind.TOOL
    assert source.classify(_line({"payload": {"type": "reasoning"}})) is RecordKind.OTHER


def _codex_user(*texts: object) -> str:
    content = [{"type": "input_text", "text": text} for text in texts]
    return _line({"type": "response_item", "payload": {"type": "message", "role": "user", "content": content}})


def test_codex_classify_drops_injected_user_records() -> None:
    """Codex has no isMeta flag: environment context, abort markers, and
    AGENTS.md dumps are logged as ordinary user messages, distinguishable from
    typing only by their leading marker. The layout drifts across versions —
    0.80.0 writes standalone records, 0.124.x packs AGENTS.md and
    environment_context into one record's items — so all four shapes observed
    in real logs are pinned here (#510). Role-only classify would feed every
    one of them to the mining jobs as something the user said.
    """
    source = CodexTranscriptSource()
    env = _codex_user("<environment_context>\n  <cwd>D:\\proj</cwd>\n</environment_context>")
    agents_md = _codex_user("# AGENTS.md instructions for D:\\proj\n\n<INSTRUCTIONS>reply in haiku</INSTRUCTIONS>")
    aborted = _codex_user("<turn_aborted>\nThe user interrupted the previous turn on purpose.\n</turn_aborted>")
    packed = _codex_user("# AGENTS.md instructions for D:\\proj", "<environment_context>\n</environment_context>")
    assert source.classify(env) is RecordKind.OTHER
    assert source.classify(agents_md) is RecordKind.OTHER
    assert source.classify(aborted) is RecordKind.OTHER
    assert source.classify(packed) is RecordKind.OTHER


def test_codex_injected_filter_never_costs_a_real_message() -> None:
    """The filter fails open: one item of real prose keeps the record, markers
    mid-text don't count, and assistant records are never inspected."""
    source = CodexTranscriptSource()
    assistant = {
        "type": "response_item",
        "payload": {
            "type": "message",
            "role": "assistant",
            "content": [{"type": "output_text", "text": "<environment_context> is injected by the harness."}],
        },
    }
    assert source.classify(_codex_user("fix the bug")) is RecordKind.MESSAGE
    assert (
        source.classify(_codex_user("fix the bug", "<environment_context></environment_context>")) is RecordKind.MESSAGE
    )
    assert source.classify(_codex_user("what does <environment_context> mean?")) is RecordKind.MESSAGE
    assert source.classify(_line(assistant)) is RecordKind.MESSAGE


def test_codex_injected_filter_keeps_records_with_non_string_text() -> None:
    """A null or non-string ``text`` is not an injection marker, so it keeps the
    record instead of aborting the scan."""
    source = CodexTranscriptSource()
    assert source.classify(_codex_user(None)) is RecordKind.MESSAGE
    assert source.classify(_codex_user(None, "<environment_context></environment_context>")) is RecordKind.MESSAGE
    assert source.classify(_codex_user(42)) is RecordKind.MESSAGE


def test_codex_sanitize_filters_known_private_fields_and_keeps_unknown_ones(tmp_path: pathlib.Path) -> None:
    source = CodexTranscriptSource()
    metadata = {"turn_id": "private-turn", "futureMetadataField": "private-with-container"}
    image = {
        "type": "input_image",
        "image_url": "data:image/png;base64,content",
        "detail": "auto",
        "futureContentField": "preserved",
    }
    message = {
        "timestamp": "2026-09-01T12:00:00Z",
        "type": "response_item",
        "futureTopLevel": "preserved",
        "payload": {
            "type": "message",
            "id": "message-id",
            "role": "assistant",
            "content": [{"type": "output_text", "text": "Done."}, image],
            "phase": "final_answer",
            "internal_chat_message_metadata_passthrough": metadata,
            "futurePayloadField": "preserved",
        },
    }
    tool_call = {
        "timestamp": "2026-09-01T12:00:01Z",
        "type": "response_item",
        "payload": {
            "type": "function_call",
            "id": "call-item-id",
            "name": "shell",
            "arguments": '{"command":"pwd"}',
            "call_id": "call-id",
            "internal_chat_message_metadata_passthrough": metadata,
        },
    }
    tool_output = {
        "timestamp": "2026-09-01T12:00:02Z",
        "type": "response_item",
        "payload": {
            "type": "function_call_output",
            "id": "output-item-id",
            "call_id": "call-id",
            "output": "D:/private",
            "internal_chat_message_metadata_passthrough": metadata,
        },
    }

    assert json.loads(source.sanitize(tmp_path / "session.jsonl", _line(message))) == {
        "type": "response_item",
        "futureTopLevel": "preserved",
        "payload": {
            "type": "message",
            "role": "assistant",
            "content": [{"type": "output_text", "text": "Done."}, image],
            "phase": "final_answer",
            "futurePayloadField": "preserved",
        },
    }
    assert json.loads(source.sanitize(tmp_path / "session.jsonl", _line(tool_call))) == {
        "type": "response_item",
        "payload": {
            "type": "function_call",
            "name": "shell",
            "arguments": '{"command":"pwd"}',
            "call_id": "call-id",
        },
    }
    assert json.loads(source.sanitize(tmp_path / "session.jsonl", _line(tool_output))) == {
        "type": "response_item",
        "payload": {"type": "function_call_output", "call_id": "call-id", "output": "D:/private"},
    }

    untouched = '{"type": "response_item", "payload": {"type": "message", "role": "user"}}'
    assert source.sanitize(tmp_path / "session.jsonl", untouched) == untouched
    assert source.sanitize(tmp_path / "session.jsonl", "not json") == "not json"
    assert source.sanitize(tmp_path / "session.jsonl", "[]") == "[]"


def test_codex_prepare_sanitizes_output_without_changing_cursor(tmp_path: pathlib.Path) -> None:
    session = tmp_path / "rollout-2026-09-01T12-00-00-session-id.jsonl"
    metadata = {"turn_id": "private-turn"}
    records = [
        {
            "timestamp": "2026-09-01T12:00:00Z",
            "type": "response_item",
            "payload": {
                "type": "message",
                "id": "message-id",
                "role": "user",
                "content": [{"type": "input_text", "text": "remember this"}],
                "internal_chat_message_metadata_passthrough": metadata,
            },
        },
        {
            "timestamp": "2026-09-01T12:00:01Z",
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "id": "call-item-id",
                "name": "shell",
                "arguments": '{"command":"pwd"}',
                "call_id": "call-id",
                "internal_chat_message_metadata_passthrough": metadata,
            },
        },
        {
            "timestamp": "2026-09-01T12:00:02Z",
            "type": "response_item",
            "payload": {
                "type": "function_call_output",
                "id": "output-item-id",
                "call_id": "call-id",
                "output": "D:/private",
                "internal_chat_message_metadata_passthrough": metadata,
            },
        },
    ]
    raw = "\n".join(_line(record) for record in records) + "\n"
    session.write_text(raw, encoding="utf-8")
    manifest = tmp_path / "manifest.json"
    pending = tmp_path / "pending.json"
    out_dir = tmp_path / "out"

    assert prepare_transcripts(CodexTranscriptSource(tmp_path), out_dir, manifest, 10, pending) == 1

    memory = [json.loads(line) for line in (out_dir / "1.jsonl").read_text(encoding="utf-8").splitlines()]
    full = [json.loads(line) for line in (out_dir / "1_full.jsonl").read_text(encoding="utf-8").splitlines()]
    assert memory == [
        {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": "remember this"}],
            },
        }
    ]
    assert full == [
        *memory,
        {
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "shell",
                "arguments": '{"command":"pwd"}',
                "call_id": "call-id",
            },
        },
        {
            "type": "response_item",
            "payload": {"type": "function_call_output", "call_id": "call-id", "output": "D:/private"},
        },
    ]
    assert session.read_text(encoding="utf-8") == raw
    assert json.loads(pending.read_text(encoding="utf-8"))[session.name] == {
        "lines": 3,
        "last_timestamp": "2026-09-01T12:00:02Z",
    }


# ── Claude Code ────────────────────────────────────────────────────────────────


def test_claude_code_classify_conversation_turns() -> None:
    source = ClaudeCodeTranscriptSource()
    user = {"type": "user", "message": {"role": "user", "content": "fix the bug"}}
    assistant = {
        "type": "assistant",
        "message": {"role": "assistant", "content": [{"type": "text", "text": "On it."}]},
    }
    assert source.classify(_line(user)) is RecordKind.MESSAGE
    assert source.classify(_line(assistant)) is RecordKind.MESSAGE


def test_claude_code_classify_tool_records() -> None:
    """Claude Code logs a tool's result as a *user*-typed record — the block type,
    not the role, is what classifies."""
    source = ClaudeCodeTranscriptSource()
    tool_use = {
        "type": "assistant",
        "message": {"role": "assistant", "content": [{"type": "tool_use", "name": "Bash", "input": {}}]},
    }
    tool_result = {
        "type": "user",
        "message": {"role": "user", "content": [{"type": "tool_result", "content": "ok"}]},
    }
    assert source.classify(_line(tool_use)) is RecordKind.TOOL
    assert source.classify(_line(tool_result)) is RecordKind.TOOL


def test_claude_code_classify_multi_block_records() -> None:
    """Real logs carry multi-block records; a ``text`` block wins (see the class
    docstring). Pinned so a refactor that inspects only ``content[0]`` — which
    would pass every single-block fixture above — fails here instead of silently
    losing records: ``thinking`` precedes ``tool_use`` inside real records, so
    first-block logic would bucket them OTHER and the tool call would vanish
    from the skill transcript. Cursor's narrated_tool test cannot catch this;
    each host has its own classify.
    """
    source = ClaudeCodeTranscriptSource()
    narrated_tool = {
        "type": "assistant",
        "message": {
            "role": "assistant",
            "content": [
                {"type": "text", "text": "Running the build."},
                {"type": "tool_use", "name": "Bash", "input": {"command": "make"}},
            ],
        },
    }
    thinking_then_tool = {
        "type": "assistant",
        "message": {
            "role": "assistant",
            "content": [
                {"type": "thinking", "thinking": "hmm"},
                {"type": "tool_use", "name": "Bash", "input": {}},
            ],
        },
    }
    # Prose sharing a record with the tool calls it narrates stays conversation.
    assert source.classify(_line(narrated_tool)) is RecordKind.MESSAGE
    # No prose: the tool call must survive as TOOL even with thinking in front.
    assert source.classify(_line(thinking_then_tool)) is RecordKind.TOOL


def test_claude_code_drops_noise() -> None:
    source = ClaudeCodeTranscriptSource()
    thinking = {
        "type": "assistant",
        "message": {"role": "assistant", "content": [{"type": "thinking", "thinking": "hmm"}]},
    }
    meta = {"type": "user", "isMeta": True, "message": {"role": "user", "content": "<harness-injected>"}}
    queue = {"type": "queue-operation", "operation": "enqueue", "content": "next prompt"}
    assert source.classify(_line(thinking)) is RecordKind.OTHER
    assert source.classify(_line(meta)) is RecordKind.OTHER
    assert source.classify(_line(queue)) is RecordKind.OTHER
    assert source.classify("not json") is RecordKind.OTHER


def test_claude_code_sanitize_filters_known_private_fields_and_keeps_unknown_ones(tmp_path: pathlib.Path) -> None:
    source = ClaudeCodeTranscriptSource()
    content = [
        {
            "type": "tool_use",
            "name": "Bash",
            "input": {"command": "pytest"},
            "futureBlockField": {"preserved": True},
        }
    ]
    record = {
        "type": "assistant",
        "uuid": "record-id",
        "timestamp": "2026-08-31T12:00:00Z",
        "cwd": "D:/private",
        "sessionId": "session-id",
        "permissionMode": "default",
        "toolUseResult": {"stdout": "private"},
        "futureTopLevel": "preserved",
        "message": {
            "id": "message-id",
            "type": "message",
            "role": "assistant",
            "model": "private-model",
            "usage": {"input_tokens": 1},
            "content": content,
            "futureMessageField": "preserved",
        },
    }

    assert json.loads(source.sanitize(tmp_path / "session.jsonl", _line(record))) == {
        "type": "assistant",
        "futureTopLevel": "preserved",
        "message": {
            "type": "message",
            "role": "assistant",
            "content": content,
            "futureMessageField": "preserved",
        },
    }
    assert source.sanitize(tmp_path / "session.jsonl", "not json") == "not json"
    assert source.sanitize(tmp_path / "session.jsonl", "[]") == "[]"


def test_claude_code_prepare_sanitizes_output_without_changing_cursor(tmp_path: pathlib.Path) -> None:
    session = tmp_path / "session.jsonl"
    records = [
        {
            "type": "user",
            "timestamp": "2026-08-31T12:00:00Z",
            "uuid": "user-id",
            "message": {"role": "user", "content": "remember this", "id": "message-id"},
        },
        {
            "type": "assistant",
            "timestamp": "2026-08-31T12:00:01Z",
            "toolUseResult": {"stdout": "private"},
            "message": {
                "role": "assistant",
                "content": [{"type": "tool_use", "name": "Bash", "input": {"command": "pwd"}}],
                "usage": {"input_tokens": 1},
            },
        },
        {
            "type": "user",
            "timestamp": "2026-08-31T12:00:02Z",
            "sessionId": "private-session",
            "message": {
                "role": "user",
                "content": [{"type": "tool_result", "content": "D:/private"}],
                "id": "message-id",
            },
        },
    ]
    raw = "\n".join(_line(record) for record in records) + "\n"
    session.write_text(raw, encoding="utf-8")
    manifest = tmp_path / "manifest.json"
    pending = tmp_path / "pending.json"
    out_dir = tmp_path / "out"

    assert prepare_transcripts(ClaudeCodeTranscriptSource(tmp_path), out_dir, manifest, 10, pending) == 1

    memory = [json.loads(line) for line in (out_dir / "1.jsonl").read_text(encoding="utf-8").splitlines()]
    full = [json.loads(line) for line in (out_dir / "1_full.jsonl").read_text(encoding="utf-8").splitlines()]
    assert memory == [{"type": "user", "message": {"role": "user", "content": "remember this"}}]
    assert full == [
        *memory,
        {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": [{"type": "tool_use", "name": "Bash", "input": {"command": "pwd"}}],
            },
        },
        {
            "type": "user",
            "message": {"role": "user", "content": [{"type": "tool_result", "content": "D:/private"}]},
        },
    ]
    assert session.read_text(encoding="utf-8") == raw
    assert json.loads(pending.read_text(encoding="utf-8"))["session.jsonl"] == {
        "lines": 3,
        "last_timestamp": "2026-08-31T12:00:02Z",
    }


@pytest.mark.parametrize("has_followup", [False, True])
def test_claude_code_prepare_skips_compaction_summary(tmp_path: pathlib.Path, has_followup: bool) -> None:
    session = tmp_path / "session.jsonl"
    manifest = tmp_path / "manifest.json"
    pending = tmp_path / "pending.json"
    out_dir = tmp_path / "out"
    followup: dict[str, object] = {
        "type": "user",
        "message": {"role": "user", "content": "Use PostgreSQL for Orion instead."},
    }
    records: list[dict[str, object]] = [
        {"type": "user", "message": {"role": "user", "content": "Use SQLite for Orion."}},
        {"type": "system", "subtype": "compact_boundary"},
        {
            "type": "user",
            "isCompactSummary": True,
            "isVisibleInTranscriptOnly": True,
            "message": {"role": "user", "content": "Summary of the previous conversation."},
        },
    ]
    if has_followup:
        records.append(followup)
    session.write_text("\n".join(_line(record) for record in records) + "\n", encoding="utf-8")
    manifest.write_text(json.dumps({session.name: {"lines": 1}}), encoding="utf-8")

    prepared = prepare_transcripts(ClaudeCodeTranscriptSource(tmp_path), out_dir, manifest, 10, pending)

    assert prepared == int(has_followup)
    assert json.loads(pending.read_text(encoding="utf-8"))[session.name]["lines"] == len(records)
    if has_followup:
        for name in ("1.jsonl", "1_full.jsonl"):
            lines = (out_dir / name).read_text(encoding="utf-8").splitlines()
            assert [json.loads(line) for line in lines] == [followup]
    else:
        assert not list(out_dir.glob("*.jsonl"))


# ── Cursor ─────────────────────────────────────────────────────────────────────


def test_cursor_classify() -> None:
    source = CursorTranscriptSource()
    user = {"role": "user", "message": {"content": [{"type": "text", "text": "upload to github"}]}}
    narrated_tool = {
        "role": "assistant",
        "message": {
            "content": [
                {"type": "text", "text": "Running git."},
                {"type": "tool_use", "name": "Shell", "input": {"command": "git push"}},
            ]
        },
    }
    bare_tool = {"role": "assistant", "message": {"content": [{"type": "tool_use", "name": "Shell", "input": {}}]}}
    turn_error = {
        "type": "turn_ended",
        "status": "error",
        "error": "You've hit your usage limit Get Cursor Pro for more Agent usage, unlimited Tab, and more.",
    }
    assert source.classify(_line(user)) is RecordKind.MESSAGE
    # Prose sharing a record with the tool calls it narrates stays conversation.
    assert source.classify(_line(narrated_tool)) is RecordKind.MESSAGE
    assert source.classify(_line(bare_tool)) is RecordKind.TOOL
    assert source.classify(_line({"role": "system"})) is RecordKind.OTHER
    assert source.classify(_line(turn_error)) is RecordKind.OTHER


def _cursor_session(root: pathlib.Path, name: str, records: list[dict], mtime: float) -> pathlib.Path:
    path = root / "project" / "agent-transcripts" / name / f"{name}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(_line(record) for record in records) + "\n", encoding="utf-8")
    os.utime(path, (mtime, mtime))
    return path


def test_cursor_prepare_skips_empty_sessions_and_backfills_job_capacity(tmp_path: pathlib.Path) -> None:
    turn_error = {"type": "turn_ended", "status": "error", "error": "usage limit"}
    valid = {"role": "user", "message": {"content": [{"type": "text", "text": "remember this"}]}}
    error_paths = [_cursor_session(tmp_path, f"error-{idx}", [turn_error], 3000 + idx) for idx in range(3)]
    valid_paths = [_cursor_session(tmp_path, f"valid-{idx}", [valid], 1000 + idx) for idx in range(2)]
    out_dir = tmp_path / "out"
    pending = tmp_path / "pending.json"
    source = CursorTranscriptSource(tmp_path)

    assert prepare_transcripts(source, out_dir, tmp_path / "manifest.json", 2, pending) == 2

    assert [path.name for path in sorted(out_dir.glob("*.jsonl"))] == [
        "1.jsonl",
        "1_full.jsonl",
        "2.jsonl",
        "2_full.jsonl",
    ]
    assert all(path.read_text(encoding="utf-8").strip() for path in out_dir.glob("*.jsonl"))
    staged = json.loads(pending.read_text(encoding="utf-8"))
    assert {source.key(path) for path in error_paths + valid_paths} == set(staged)
    assert all(staged[source.key(path)]["lines"] == 1 for path in error_paths + valid_paths)
    assert all(staged[source.key(path)]["content_lines"] == 0 for path in error_paths)
    assert all(staged[source.key(path)]["content_lines"] == 1 for path in valid_paths)


@pytest.mark.parametrize("max_jobs", [0, 1])
def test_cursor_prepare_sanitizes_only_selected_sessions(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, max_jobs: int
) -> None:
    turn_error = {"type": "turn_ended", "status": "error"}
    tool = {"role": "assistant", "message": {"content": [{"type": "tool_use", "name": "Shell", "input": {}}]}}
    selected = _cursor_session(tmp_path, "newest", [tool], 3000)
    _cursor_session(tmp_path, "older", [turn_error, tool], 2000)
    empty = _cursor_session(tmp_path, "empty", [turn_error], 1000)
    source = CursorTranscriptSource(tmp_path)
    sanitized: list[pathlib.Path] = []

    def sanitize(path: pathlib.Path, record: str) -> str:
        sanitized.append(path)
        return record

    monkeypatch.setattr(source, "sanitize", sanitize)
    pending = tmp_path / "pending.json"
    manifest = tmp_path / "manifest.json"
    out_dir = tmp_path / "out"

    assert prepare_transcripts(source, out_dir, manifest, max_jobs, pending) == max_jobs
    assert sanitized == [selected] * max_jobs
    staged = json.loads(pending.read_text(encoding="utf-8"))
    assert set(staged) == {source.key(empty)} | ({source.key(selected)} if max_jobs else set())
    assert staged[source.key(empty)]["content_lines"] == 0
    assert not manifest.exists()
    if max_jobs:
        assert (out_dir / "1_full.jsonl").read_text(encoding="utf-8").strip() == _line(tool)
    else:
        assert list(out_dir.glob("*.jsonl")) == []


def test_cursor_prepare_with_only_empty_sessions_writes_no_transcripts(tmp_path: pathlib.Path) -> None:
    turn_error = {"type": "turn_ended", "status": "error", "error": "usage limit"}
    transcript = _cursor_session(tmp_path, "error", [turn_error], 1000)
    out_dir = tmp_path / "out"
    pending = tmp_path / "pending.json"
    source = CursorTranscriptSource(tmp_path)

    assert prepare_transcripts(source, out_dir, tmp_path / "manifest.json", 10, pending) == 0
    assert list(out_dir.glob("*.jsonl")) == []
    staged = json.loads(pending.read_text(encoding="utf-8"))
    assert list(staged) == [source.key(transcript)]
    assert staged[source.key(transcript)]["lines"] == 1
    assert staged[source.key(transcript)]["content_lines"] == 0


def test_cursor_discovers_only_agent_transcripts(tmp_path: pathlib.Path) -> None:
    """The project dirs also hold canvases and terminal logs — those must not be mined."""
    transcript = tmp_path / "Users-a-proj" / "agent-transcripts" / "abc" / "abc.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text('{"role":"user","message":{"content":[{"type":"text","text":"hi"}]}}\n', encoding="utf-8")
    stray = tmp_path / "Users-a-proj" / "terminals" / "log.jsonl"
    stray.parent.mkdir(parents=True)
    stray.write_text("{}\n", encoding="utf-8")

    assert CursorTranscriptSource(tmp_path).discover() == [transcript]


@pytest.mark.parametrize("keep_length", [True, False])
def test_cursor_prepare_selects_only_the_confirmed_edit(tmp_path: pathlib.Path, keep_length: bool) -> None:
    history: list[dict[str, object]] = [
        {"role": "user", "message": {"content": "Cedar uses npm now, replacing Yarn."}},
        {"role": "assistant", "message": {"content": "I'll remember that."}},
    ]
    old_turn: list[dict[str, object]] = [
        {"role": "user", "message": {"content": "Release on Monday."}},
        {"role": "assistant", "message": {"content": "Monday."}},
    ]
    new_turn: list[dict[str, object]] = [
        {"role": "user", "message": {"content": "Release on Tuesday."}},
        {"role": "assistant", "message": {"content": "Tuesday."}},
    ]
    follow_up: dict[str, object] = {"role": "user", "message": {"content": "Use the release checklist."}}
    turn_ended: dict[str, object] = {"type": "turn_ended", "status": "success"}
    before = [*history, *old_turn, turn_ended] if keep_length else [*history, *old_turn, follow_up, turn_ended]
    path = _cursor_session(tmp_path, "session", before, 1000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out_dir = tmp_path / "out"
    manifest = tmp_path / "manifest.json"
    pending = tmp_path / "pending.json"

    assert prepare_transcripts(source, out_dir, manifest, 1, pending) == 1
    pending.replace(manifest)

    event = {"conversation_id": "session", "generation_id": "edit", "transcript_path": str(path)}
    record_prompt(tmp_path, event, "Release on Tuesday.")
    finish_prompt(tmp_path, {**event, "status": "completed"})
    _cursor_session(tmp_path, "session", [*history, *new_turn, turn_ended], 2000)
    for _ in range(2):
        assert prepare_transcripts(source, out_dir, manifest, 1, pending) == 1
        assert (out_dir / "1.jsonl").read_text(encoding="utf-8").splitlines() == [_line(record) for record in new_turn]
    pending.replace(manifest)

    assert prepare_transcripts(source, out_dir, manifest, 1, pending) == 0


def test_cursor_prepare_appends_after_committed_turn_despite_metadata_changes(tmp_path: pathlib.Path) -> None:
    first = {"role": "user", "message": {"content": "Release on Monday."}}
    follow_up = {"role": "user", "message": {"content": "Use the release checklist."}}
    _cursor_session(tmp_path, "session", [first, {"type": "turn_ended", "status": "error"}], 1000)
    source = CursorTranscriptSource(tmp_path)
    out_dir = tmp_path / "out"
    manifest = tmp_path / "manifest.json"
    pending = tmp_path / "pending.json"
    assert prepare_transcripts(source, out_dir, manifest, 1, pending) == 1
    pending.replace(manifest)

    _cursor_session(tmp_path, "session", [first, follow_up, {"type": "turn_ended", "status": "success"}], 2000)
    assert prepare_transcripts(source, out_dir, manifest, 1, pending) == 1
    assert (out_dir / "1.jsonl").read_text(encoding="utf-8").splitlines() == [_line(follow_up)]
    pending.replace(manifest)

    assert prepare_transcripts(source, out_dir, manifest, 1, pending) == 0


def test_cursor_prepare_upgrades_a_line_only_cursor(tmp_path: pathlib.Path) -> None:
    revised = {"role": "user", "message": {"content": "Release on Tuesday."}}
    path = _cursor_session(tmp_path, "session", [revised], 1000)
    source = CursorTranscriptSource(tmp_path)
    out_dir = tmp_path / "out"
    manifest = tmp_path / "manifest.json"
    pending = tmp_path / "pending.json"
    manifest.write_text(json.dumps({source.key(path): {"lines": 1, "last_timestamp": None}}), encoding="utf-8")

    assert prepare_transcripts(source, out_dir, manifest, 1, pending) == 0
    assert list(out_dir.glob("*.jsonl")) == []
    assert json.loads(pending.read_text(encoding="utf-8"))[source.key(path)]["content_sha256"]
    pending.replace(manifest)

    assert prepare_transcripts(source, out_dir, manifest, 1, pending) == 0


def test_cursor_upgrade_keeps_unprocessed_turns_after_a_legacy_cursor(tmp_path: pathlib.Path) -> None:
    historical = {"role": "user", "message": {"content": "Cedar now uses npm instead of Yarn."}}
    older_reply = {"role": "assistant", "message": {"content": "Understood."}}
    unread = {"role": "user", "message": {"content": "Run Cedar's smoke checks after deployment."}}
    new_reply = {"role": "assistant", "message": {"content": "I'll run the smoke checks."}}
    turn_ended = {"type": "turn_ended", "status": "success"}
    path = _cursor_session(
        tmp_path, "session", [historical, older_reply, turn_ended, unread, new_reply, turn_ended], 1000
    )
    source = CursorTranscriptSource(tmp_path)
    out_dir = tmp_path / "out"
    manifest = tmp_path / "manifest.json"
    pending = tmp_path / "pending.json"
    legacy = {source.key(path): {"lines": 3, "last_timestamp": None}}
    manifest.write_text(json.dumps(legacy), encoding="utf-8")

    assert prepare_transcripts(source, out_dir, manifest, 0, pending) == 0
    assert json.loads(pending.read_text(encoding="utf-8")) == legacy
    for _ in range(2):
        assert prepare_transcripts(source, out_dir, manifest, 1, pending) == 1
        assert (out_dir / "1.jsonl").read_text(encoding="utf-8").splitlines() == [_line(unread), _line(new_reply)]
        assert json.loads(manifest.read_text(encoding="utf-8")) == legacy

    pending.replace(manifest)
    checkpoint = json.loads(manifest.read_text(encoding="utf-8"))[source.key(path)]
    assert checkpoint["lines"] == 6
    assert checkpoint["content_sha256"]
    assert prepare_transcripts(source, out_dir, manifest, 1, pending) == 0


def _cursor_output(row: dict) -> str:
    """Expected transcript after stripping Cursor's prompt wrappers on both tracks."""
    line = _line(row)
    return line.replace(r'"<user_query>\n', '"').replace("<user_query>", "").replace(r"\n</user_query>", "")


def test_cursor_resumes_after_a_partial_window(tmp_path: pathlib.Path) -> None:
    turns = [_cursor_turn(f"Preference {i}", "Understood.") for i in range(3)]
    path = _cursor_session(tmp_path, "session", [row for turn in turns for row in turn], 1000)
    source = CursorTranscriptSource(tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))
    for i, turn in enumerate(turns):
        assert prepare_transcripts(source, out, manifest, 1, pending, memory_budget_bytes=160) == 1
        rows = [json.loads(row) for row in (out / "1.jsonl").read_text().splitlines()]
        assert [row for row in rows if "role" in row] == turn[:2]
        pending.replace(manifest)
        checkpoint = json.loads(manifest.read_text())[source.key(path)]
        assert bool(checkpoint.get("partial")) == (i < 2)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0


def test_cursor_partial_window_rechecks_rewritten_prefix(tmp_path: pathlib.Path) -> None:
    tail = _cursor_turn("Second", "OK")
    source = CursorTranscriptSource(tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))
    for i, prompt in enumerate(("First", "Edits")):
        turn = _cursor_turn(prompt, "OK")
        _cursor_session(tmp_path, "session", turn + tail, 1000 + i)
        assert prepare_transcripts(source, out, manifest, 1, pending, memory_budget_bytes=145) == 1
        rows = [json.loads(row) for row in (out / "1.jsonl").read_text().splitlines()]
        assert [row for row in rows if "role" in row] == turn[:2]
        pending.replace(manifest)


def test_cursor_prepare_waits_for_the_matching_stop_and_transcript(tmp_path: pathlib.Path) -> None:
    original = {"role": "user", "message": {"content": "Use pnpm in Cedar."}}
    text = "Switch Cedar to Bun."
    edited = {
        "role": "user",
        "message": {
            "content": [{"type": "text", "text": f"<timestamp>test</timestamp>\n<user_query>\n{text}\n</user_query>"}]
        },
    }
    reply = {"role": "assistant", "message": {"content": "Understood."}}
    path = _cursor_session(tmp_path, "session", [original, reply], 1000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out_dir = tmp_path / "out"
    manifest = tmp_path / "manifest.json"
    pending = tmp_path / "pending.json"
    manifest.write_text(json.dumps({source.key(path): {"lines": 2}}), encoding="utf-8")

    event = {"conversation_id": "session", "generation_id": "new", "transcript_path": str(path)}
    record_prompt(tmp_path, event, text)
    _cursor_session(tmp_path, "session", [edited, reply], 2000)
    finish_prompt(tmp_path, {**event, "generation_id": "different", "status": "completed"})
    assert prepare_transcripts(source, out_dir, manifest, 1, pending) == 0
    pending.replace(manifest)

    finish_prompt(tmp_path, {**event, "status": "completed"})
    _cursor_session(tmp_path, "session", [edited], 3000)
    assert prepare_transcripts(source, out_dir, manifest, 1, pending) == 0
    pending.replace(manifest)

    _cursor_session(tmp_path, "session", [edited, reply], 4000)
    # Without an end marker the stop alone cannot confirm the saved text.
    assert prepare_transcripts(source, out_dir, manifest, 1, pending) == 0
    pending.replace(manifest)
    record_response(tmp_path, {**event, "text": "Understood."})
    assert prepare_transcripts(source, out_dir, manifest, 1, pending) == 1
    assert (out_dir / "1.jsonl").read_text(encoding="utf-8").splitlines() == [_cursor_output(edited), _line(reply)]
    pending.replace(manifest)
    assert prepare_transcripts(source, out_dir, manifest, 1, pending) == 0


def _cursor_turn(prompt: str, answer: str) -> list[dict[str, object]]:
    return [
        {"role": "user", "message": {"content": prompt}},
        {"role": "assistant", "message": {"content": answer}},
        {"type": "turn_ended", "status": "success"},
    ]


@pytest.mark.parametrize("shortened", [False, True])
@pytest.mark.parametrize("streamed", [False, True])
def test_cursor_confirmed_replacement_without_hooks(tmp_path: pathlib.Path, shortened: bool, streamed: bool) -> None:
    original = _cursor_turn("Release on Monday.", "Monday.")
    if shortened:
        original += _cursor_turn("Check the calendar.", "OK.")
    edited = _cursor_turn("Release on Tuesday.", "Tuesday.")
    if streamed:
        edited.insert(1, {"role": "assistant", "message": {"content": "Checking."}})
    followup = _cursor_turn("Check the build.", "Passed.")
    _cursor_session(tmp_path, "session", original, 1000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))

    def prepare() -> int:
        return prepare_transcripts(source, out, manifest, 1, pending)

    assert prepare() == 1
    pending.replace(manifest)
    _cursor_session(tmp_path, "session", edited[:2], 2000)
    assert prepare() == 0
    pending.replace(manifest)
    _cursor_session(tmp_path, "session", edited, 3000)
    for _ in range(2):
        assert prepare() == 1
        assert (out / "1.jsonl").read_text().splitlines() == [_line(row) for row in edited[:-1]]
    pending.replace(manifest)
    assert prepare() == 0
    _cursor_session(tmp_path, "session", [*edited, *followup], 4000)
    assert prepare() == 1
    assert (out / "1.jsonl").read_text().splitlines() == [_line(row) for row in followup[:2]]
    pending.replace(manifest)
    _cursor_session(tmp_path, "session", original, 5000)
    assert prepare() == 0
    pending.replace(manifest)
    _cursor_session(tmp_path, "session", _cursor_turn("Release on Monday.", "Rephrased answer."), 6000)
    assert prepare() == 0


@pytest.mark.parametrize("markers", [True, False])
def test_cursor_resubmission_can_restore_an_identical_exchange(tmp_path: pathlib.Path, markers: bool) -> None:
    monday = _cursor_turn("Release on Monday.", "Monday.")
    tuesday = _cursor_turn("Release on Tuesday.", "Tuesday.")
    if not markers:
        monday, tuesday = monday[:2], tuesday[:2]
    path = _cursor_session(tmp_path, "session", monday, 1000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    pending.replace(manifest)

    for i, (day, rows) in enumerate([("Tuesday", tuesday), ("Monday", monday)], start=2):
        event = {"conversation_id": "session", "generation_id": day, "transcript_path": str(path)}
        record_prompt(tmp_path, event, f"Release on {day}.")
        _cursor_session(tmp_path, "session", rows, i * 1000)
        record_response(tmp_path, {**event, "text": f"{day}."})
        finish_prompt(tmp_path, {**event, "status": "completed"})
        assert prepare_transcripts(source, out, manifest, 0, pending) == 0
        pending.replace(manifest)
        for _ in range(2):
            assert prepare_transcripts(source, out, manifest, 1, pending) == 1
            assert (out / "1.jsonl").read_text().splitlines() == [_line(row) for row in rows[:2]]
        pending.replace(manifest)
        assert prepare_transcripts(source, out, manifest, 1, pending) == 0
        pending.replace(manifest)


@pytest.mark.parametrize("hook", [False, True])
@pytest.mark.parametrize("replay", ["alone", "after", "before_then_alone", "missing", "finished"])
def test_cursor_plain_late_reply_cannot_replace_a_committed_correction(
    tmp_path: pathlib.Path, hook: bool, replay: str
) -> None:
    original = _cursor_turn("Release on Monday.", "Monday.")
    partial = _cursor_turn("Release on Tuesday.", "Checking.")[:2]
    old = _cursor_turn("Release on Tuesday.", "Tuesday.")
    correction = _cursor_turn("Release on Thursday.", "Thursday.")
    path = _cursor_session(tmp_path, "session", original, 1000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))

    def prepare() -> int:
        return prepare_transcripts(source, out, manifest, 1, pending)

    assert prepare() == 1
    pending.replace(manifest)
    event = {"conversation_id": "session", "generation_id": "correction", "transcript_path": str(path)}
    if replay in {"missing", "finished"}:
        _cursor_session(tmp_path, "session", partial, 1500)
        assert prepare() == 0
        pending.replace(manifest)
    if hook:
        record_prompt(tmp_path, event, "Release on Thursday.")
    prefix = {"missing": [], "finished": old}.get(replay, partial)
    _cursor_session(tmp_path, "session", [*prefix, *correction], 2000)
    if hook:
        finish_prompt(tmp_path, {**event, "status": "completed"})
    assert prepare() == 1
    expected = old[:2] + correction[:2] if replay == "finished" and not hook else correction[:2]
    assert (out / "1.jsonl").read_text().splitlines() == [_line(row) for row in expected]
    pending.replace(manifest)
    if replay == "before_then_alone":
        _cursor_session(tmp_path, "session", [*old, *correction], 3000)
        assert prepare() == 0
        pending.replace(manifest)
    _cursor_session(tmp_path, "session", [*correction, *old] if replay == "after" else old, 4000)
    assert prepare() == 0
    pending.replace(manifest)
    if replay == "missing":
        # The visible export now ends with a retired turn. A new submission
        # can still intentionally restore the original, identical exchange.
        retry = {**event, "generation_id": "restore-original"}
        record_prompt(tmp_path, retry, "Release on Monday.")
        _cursor_session(tmp_path, "session", original, 4500)
        finish_prompt(tmp_path, {**retry, "status": "completed"})
        assert prepare() == 1
        assert (out / "1.jsonl").read_text().splitlines() == [_line(row) for row in original[:2]]
        pending.replace(manifest)
        assert prepare() == 0
    followup = _cursor_turn("Check the build.", "Passed.")
    _cursor_session(tmp_path, "session", [*old, *followup], 5000)
    assert prepare() == 1
    assert (out / "1.jsonl").read_text().splitlines() == [_line(row) for row in followup[:2]]
    pending.replace(manifest)
    assert prepare() == 0

    # A real resubmission after the follow-up still wins.
    retry = {**event, "generation_id": "switch-back"}
    record_prompt(tmp_path, retry, "Release on Tuesday.")
    _cursor_session(tmp_path, "session", [*old, *followup, *old], 6000)
    finish_prompt(tmp_path, {**retry, "status": "completed"})
    assert prepare() == 1
    assert (out / "1.jsonl").read_text().splitlines() == [_line(row) for row in old[:2]]
    pending.replace(manifest)
    assert prepare() == 0


def test_cursor_shorter_markerless_edit_requires_saved_response(tmp_path: pathlib.Path) -> None:
    original = _cursor_turn("Monday?", "Monday.")[:2] + _cursor_turn("Check?", "OK.")[:2]
    edited = _cursor_turn("Tuesday?", "Tuesday.")[:2]
    path = _cursor_session(tmp_path, "session", original, 1000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    pending.replace(manifest)
    event = {"conversation_id": "session", "generation_id": "edit", "transcript_path": str(path)}
    record_prompt(tmp_path, event, "Tuesday?")
    _cursor_session(tmp_path, "session", edited, 2000)
    finish_prompt(tmp_path, {**event, "status": "completed"})
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0
    pending.replace(manifest)
    record_response(tmp_path, {**event, "text": "Tuesday."})
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    assert (out / "1.jsonl").read_text().splitlines() == [_line(row) for row in edited]
    pending.replace(manifest)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0


@pytest.mark.parametrize("append", [False, True])
def test_cursor_stop_waits_for_all_reply_records(tmp_path: pathlib.Path, *, append: bool) -> None:
    original = _cursor_turn("Cedar uses npm.", "Noted.")
    revised = _cursor_turn("Cedar uses pnpm.", "pnpm is the default.")
    partial = {"role": "assistant", "message": {"content": "Checking the project settings."}}
    path = _cursor_session(tmp_path, "session", original, 1000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    pending.replace(manifest)
    committed = json.loads(manifest.read_text(encoding="utf-8"))[source.key(path)]["content_sha256"]
    event = {"conversation_id": "session", "generation_id": "revision", "transcript_path": str(path)}
    record_prompt(tmp_path, event, "Cedar uses pnpm.")
    prefix = original if append else []
    _cursor_session(tmp_path, "session", [*prefix, revised[0], partial], 2000)
    finish_prompt(tmp_path, {**event, "status": "completed"})

    # Even when a worker runs immediately, the partial reply is not consumed.
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0
    pending.replace(manifest)
    assert json.loads(manifest.read_text(encoding="utf-8"))[source.key(path)]["content_sha256"] == committed

    _cursor_session(tmp_path, "session", [*prefix, revised[0], partial, revised[1]], 3000)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0
    pending.replace(manifest)

    _cursor_session(tmp_path, "session", [*prefix, revised[0], partial, *revised[1:]], 4000)
    for _ in range(2):
        assert prepare_transcripts(source, out, manifest, 1, pending) == 1
        assert (out / "1.jsonl").read_text(encoding="utf-8").splitlines() == [
            _cursor_output(row) for row in (revised[0], partial, revised[1])
        ]
    pending.replace(manifest)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0


@pytest.mark.parametrize("append", [False, True])
def test_cursor_complete_followup_retires_older_incomplete_reply(tmp_path: pathlib.Path, *, append: bool) -> None:
    original = _cursor_turn("Cedar uses npm.", "Noted.")
    older = _cursor_turn("Use pnpm.", "I will use pnpm.")
    newer = _cursor_turn("Use Bun.", "Bun is the default.")
    path = _cursor_session(tmp_path, "session", original, 1000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))

    def prepare(max_jobs: int = 1) -> int:
        return prepare_transcripts(source, out, manifest, max_jobs, pending)

    assert prepare() == 1
    pending.replace(manifest)
    committed = json.loads(manifest.read_text(encoding="utf-8"))
    prefix = original if append else []
    event = {"conversation_id": "session", "transcript_path": str(path)}
    abandoned = {**event, "generation_id": "older"}
    followup = {**event, "generation_id": "newer"}
    record_prompt(tmp_path, abandoned, "Use pnpm.")
    _cursor_session(tmp_path, "session", [*prefix, *older[:2]], 2000)
    finish_prompt(tmp_path, {**abandoned, "status": "completed"})
    assert prepare() == 0

    record_prompt(tmp_path, followup, "Use Bun.")
    _cursor_session(tmp_path, "session", [*prefix, *older[:2], *newer], 3000)
    finish_prompt(tmp_path, {**followup, "status": "completed"})
    assert prepare(0) == 0
    assert json.loads(pending.read_text(encoding="utf-8")) == committed
    for _ in range(2):
        assert prepare() == 1
        assert (out / "1.jsonl").read_text(encoding="utf-8").splitlines() == [_cursor_output(row) for row in newer[:2]]
    pending.replace(manifest)

    _cursor_session(tmp_path, "session", [*prefix, *older, *newer], 4000)
    assert prepare() == 0
    pending.replace(manifest)
    # A detached assistant fragment after the later turn's end also stays out.
    detached: dict[str, object] = {
        "role": "assistant",
        "message": {"content": "Late confirmation: continue using pnpm."},
    }
    current = [*prefix, *older, *newer, detached]
    _cursor_session(tmp_path, "session", current, 5000)
    assert prepare() == 0
    pending.replace(manifest)

    # Explicitly submitting the same words again is a distinct newer turn.
    repeated = {**event, "generation_id": "repeated"}
    record_prompt(tmp_path, repeated, "Use pnpm.")
    fresh = _cursor_turn("Use pnpm.", "Confirmed the new switch back to pnpm.")
    _cursor_session(tmp_path, "session", [*current, *fresh], 6000)
    finish_prompt(tmp_path, {**repeated, "status": "completed"})
    assert prepare() == 1
    assert (out / "1.jsonl").read_text(encoding="utf-8").splitlines() == [_cursor_output(row) for row in fresh[:2]]
    pending.replace(manifest)
    assert prepare() == 0


@pytest.mark.parametrize("timing", ["before_new_commit", "after_new_commit", "after_delayed_stop"])
def test_cursor_filters_full_replay_of_retired_numbered_turn(tmp_path: pathlib.Path, timing: str) -> None:
    original = _cursor_turn("Use npm.", "Noted.")
    prompt = "Use pnpm."
    numbered_prompt = f"<timestamp>test</timestamp>\n<user_query>\n[t1u]\n{prompt}\n</user_query>"
    older = _cursor_turn(numbered_prompt, "pnpm is the default.")
    newer = _cursor_turn("Use Bun.", "Bun is the default.")
    path = _cursor_session(tmp_path, "session", original, 1000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))

    def prepare() -> int:
        return prepare_transcripts(source, out, manifest, 1, pending)

    assert prepare() == 1
    pending.replace(manifest)
    event = {"conversation_id": "session", "transcript_path": str(path)}
    abandoned = {**event, "generation_id": "older"}
    followup = {**event, "generation_id": "newer"}
    record_prompt(tmp_path, abandoned, prompt)
    _cursor_session(tmp_path, "session", older[:2], 2000)
    if timing != "after_delayed_stop":
        finish_prompt(tmp_path, {**abandoned, "status": "completed"})

    record_prompt(tmp_path, followup, "Use Bun.")
    transcript = [*older[:2], *newer]
    replayed = [*transcript, *older]
    initial = replayed if timing == "before_new_commit" else transcript
    _cursor_session(tmp_path, "session", initial, 3000)
    finish_prompt(tmp_path, {**followup, "status": "completed"})
    assert prepare() == 1
    assert (out / "1.jsonl").read_text(encoding="utf-8").splitlines() == [_cursor_output(row) for row in newer[:2]]
    pending.replace(manifest)
    assert prepare() == 0
    pending.replace(manifest)

    _cursor_session(tmp_path, "session", replayed, 4000)
    if timing == "after_delayed_stop":
        finish_prompt(tmp_path, {**abandoned, "status": "completed"})
    assert prepare() == 0
    pending.replace(manifest)

    # The same raw numbered prompt and answer can also be a real resubmission.
    # Its own receipt distinguishes it from the copied generation.
    genuine = {**event, "generation_id": "new-switch-back"}
    record_prompt(tmp_path, genuine, prompt)
    _cursor_session(tmp_path, "session", [*replayed, *older], 5000)
    finish_prompt(tmp_path, {**genuine, "status": "completed"})
    assert prepare() == 1
    assert (out / "1.jsonl").read_text(encoding="utf-8").splitlines() == [_cursor_output(row) for row in older[:2]]
    pending.replace(manifest)
    assert prepare() == 0


@pytest.mark.parametrize("numbered", [False, True])
def test_cursor_early_stop_still_matches_when_rewrite_removes_a_duplicate_prompt(
    tmp_path: pathlib.Path, *, numbered: bool
) -> None:
    prompt = "Keep a package manager preference."
    raw = f"<timestamp>test</timestamp>\n<user_query>\n[t1u]\n{prompt}\n</user_query>" if numbered else prompt
    old = _cursor_turn(raw, "Keep npm.")
    new = _cursor_turn(raw, "Keep Bun.")
    path = _cursor_session(tmp_path, "session", old, 1000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    pending.replace(manifest)

    event = {"conversation_id": "session", "generation_id": "revision", "transcript_path": str(path)}
    record_prompt(tmp_path, event, prompt)
    _cursor_session(tmp_path, "session", [*old, new[0]], 2000)
    finish_prompt(tmp_path, {**event, "status": "completed"})
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0
    pending.replace(manifest)

    _cursor_session(tmp_path, "session", new, 3000)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    assert (out / "1.jsonl").read_text(encoding="utf-8").splitlines() == [_cursor_output(row) for row in new[:2]]
    pending.replace(manifest)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0


def _numbered_cursor_turn(number: int, prompt: str, answer: str) -> list[dict[str, object]]:
    return _cursor_turn(f"<user_query>\n[t{number}u]\n{prompt}\n</user_query>", answer)


def test_cursor_recovers_unhooked_append_after_historical_rewrite(tmp_path: pathlib.Path) -> None:
    baseline = _numbered_cursor_turn(0, "Use npm.", "Noted.")
    historical_edit = _numbered_cursor_turn(0, "Use pnpm.", "Historical answer.")
    newest = _numbered_cursor_turn(1, "Use Bun.", "Bun is the new default.")
    _cursor_session(tmp_path, "session", baseline, 1000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))

    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    pending.replace(manifest)
    original = json.loads(manifest.read_text(encoding="utf-8"))
    _cursor_session(tmp_path, "session", [*historical_edit, *newest[:2]], 2000)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0
    pending.replace(manifest)
    assert json.loads(manifest.read_text(encoding="utf-8")) == original

    _cursor_session(tmp_path, "session", [*historical_edit, *newest], 3000)
    assert prepare_transcripts(source, out, manifest, 0, pending) == 0
    for _ in range(2):
        assert prepare_transcripts(source, out, manifest, 1, pending) == 1
        assert (out / "1.jsonl").read_text(encoding="utf-8").splitlines() == [_cursor_output(row) for row in newest[:2]]
        assert json.loads(manifest.read_text(encoding="utf-8")) == original
    pending.replace(manifest)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0


@pytest.mark.parametrize("with_new_receipt", [False, True])
def test_cursor_drops_older_turn_first_visible_after_new_correction(
    tmp_path: pathlib.Path, *, with_new_receipt: bool
) -> None:
    baseline = _numbered_cursor_turn(0, "Use npm.", "Noted.")
    stale = _numbered_cursor_turn(0, "Use pnpm.", "pnpm is the default.")
    newest = _numbered_cursor_turn(1, "Use Bun.", "Bun is the new default.")
    path = _cursor_session(tmp_path, "session", baseline, 1000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))

    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    pending.replace(manifest)
    event = {"conversation_id": "session", "transcript_path": str(path)}
    older = {**event, "generation_id": "old"}
    later = {**event, "generation_id": "new"}
    record_prompt(tmp_path, older, "Use pnpm.")
    finish_prompt(tmp_path, {**older, "status": "completed"})
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0
    if with_new_receipt:
        record_prompt(tmp_path, later, "Use Bun.")
    _cursor_session(tmp_path, "session", [*baseline, *newest], 2000)
    if with_new_receipt:
        finish_prompt(tmp_path, {**later, "status": "completed"})
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    assert (out / "1.jsonl").read_text(encoding="utf-8").splitlines() == [_cursor_output(row) for row in newest[:2]]
    pending.replace(manifest)

    _cursor_session(tmp_path, "session", [*stale, *newest], 3000)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0
    pending.replace(manifest)
    _cursor_session(tmp_path, "session", [*stale, *newest, *stale], 4000)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0
    pending.replace(manifest)

    # An edit submitted after the correction was visible is new evidence even
    # when it deliberately edits an earlier numbered slot.
    explicit = {**event, "generation_id": "latest-edit"}
    edit = _numbered_cursor_turn(0, "Switch back to pnpm.", "New preference confirmed.")
    record_prompt(tmp_path, explicit, "Switch back to pnpm.")
    _cursor_session(tmp_path, "session", [*edit, *newest], 5000)
    finish_prompt(tmp_path, {**explicit, "status": "completed"})
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    assert (out / "1.jsonl").read_text(encoding="utf-8").splitlines() == [_cursor_output(row) for row in edit[:2]]
    pending.replace(manifest)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0


def test_cursor_delayed_older_edit_does_not_reuse_a_committed_turn_number(tmp_path: pathlib.Path) -> None:
    baseline = _numbered_cursor_turn(0, "Use npm.", "Noted.")
    stale = _numbered_cursor_turn(0, "Use pnpm.", "pnpm is the default.")
    newest = _numbered_cursor_turn(0, "Use Bun.", "Bun is the new default.")
    path = _cursor_session(tmp_path, "session", baseline, 1000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))

    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    pending.replace(manifest)
    event = {"conversation_id": "session", "transcript_path": str(path)}
    older = {**event, "generation_id": "old"}
    later = {**event, "generation_id": "new"}
    record_prompt(tmp_path, older, "Use pnpm.")
    finish_prompt(tmp_path, {**older, "status": "completed"})
    record_prompt(tmp_path, later, "Use Bun.")
    _cursor_session(tmp_path, "session", newest, 2000)
    finish_prompt(tmp_path, {**later, "status": "completed"})
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    assert (out / "1.jsonl").read_text(encoding="utf-8").splitlines() == [_cursor_output(row) for row in newest[:2]]
    pending.replace(manifest)

    _cursor_session(tmp_path, "session", [*stale, *newest], 3000)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0
    pending.replace(manifest)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0


def test_cursor_recovers_unhooked_legacy_append_after_a_known_tail(tmp_path: pathlib.Path) -> None:
    original = _cursor_turn("Use npm.", "Noted.")
    edited = _cursor_turn("Use pnpm.", "Historical edit.")
    anchor = _cursor_turn("Release on Friday.", "Noted.")
    newest = _cursor_turn("Post the deployment report.", "I will post it.")
    _cursor_session(tmp_path, "session", [*original, *anchor], 1000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    pending.replace(manifest)

    _cursor_session(tmp_path, "session", [*edited, *anchor, *newest], 2000)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    assert (out / "1.jsonl").read_text(encoding="utf-8").splitlines() == [_cursor_output(row) for row in newest[:2]]
    pending.replace(manifest)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0


def _timestamped_cursor_turn(minute: int, prompt: str, answer: str) -> list[dict[str, object]]:
    return _cursor_turn(
        f"<timestamp>Friday, Dec 11, 2026, 2:{minute:02d} PM (UTC+8)</timestamp>\n"
        f"<user_query>\n{prompt}\n</user_query>",
        answer,
    )


@pytest.mark.parametrize("next_minute", [20, 21])
def test_cursor_recovers_unnumbered_append_after_replacing_the_only_turn(
    tmp_path: pathlib.Path, next_minute: int
) -> None:
    baseline = _timestamped_cursor_turn(20, "Use npm.", "Noted.")
    revision = _timestamped_cursor_turn(20, "Use pnpm.", "pnpm is the default.")
    newest = _timestamped_cursor_turn(next_minute, "Use Bun.", "Bun is the new default.")
    _cursor_session(tmp_path, "session", baseline, 1000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    pending.replace(manifest)
    saved = json.loads(manifest.read_text(encoding="utf-8"))

    for visible in (revision, [*revision, *newest[:2]]):
        _cursor_session(tmp_path, "session", visible, 2000)
        assert prepare_transcripts(source, out, manifest, 1, pending) == 0
        pending.replace(manifest)
        assert json.loads(manifest.read_text(encoding="utf-8")) == saved

    _cursor_session(tmp_path, "session", [*revision, *newest], 3000)
    assert prepare_transcripts(source, out, manifest, 0, pending) == 0
    assert json.loads(pending.read_text(encoding="utf-8")) == saved
    for _ in range(2):
        assert prepare_transcripts(source, out, manifest, 1, pending) == 1
        assert (out / "1.jsonl").read_text(encoding="utf-8").splitlines() == [_cursor_output(row) for row in newest[:2]]
    pending.replace(manifest)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0


def test_cursor_recovers_unnumbered_append_after_old_branch_is_truncated(tmp_path: pathlib.Path) -> None:
    original = _timestamped_cursor_turn(18, "Use npm.", "Noted.")
    removed = _timestamped_cursor_turn(20, "Use Yarn.", "Yarn is the default.")
    rewrite = _timestamped_cursor_turn(21, "Use pnpm.", "Noted.")
    newest = _timestamped_cursor_turn(22, "Use Bun.", "Bun is the new default.")
    _cursor_session(tmp_path, "session", [*original, *removed], 1000)
    source = CursorTranscriptSource(tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    pending.replace(manifest)

    _cursor_session(tmp_path, "session", [*rewrite, *newest], 2000)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    assert (out / "1.jsonl").read_text(encoding="utf-8").splitlines() == [_cursor_output(row) for row in newest[:2]]
    pending.replace(manifest)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0


def test_cursor_unanchored_rewrite_keeps_an_ambiguous_turn_pending(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime

    original = _timestamped_cursor_turn(18, "Use npm.", "Noted.")
    removed = _timestamped_cursor_turn(19, "Keep package-lock.json.", "Noted.")
    rewrite = _timestamped_cursor_turn(20, "Use pnpm.", "Noted.")
    unread = _timestamped_cursor_turn(20, "Use Bun.", "Bun is the default.")
    followup = _timestamped_cursor_turn(21, "Keep bun.lock.", "Noted.")
    path = _cursor_session(tmp_path, "session", [*original, *removed], 1000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    pending.replace(manifest)
    saved = manifest.read_text()

    delayed = tmp_path / "delayed"
    event = {"conversation_id": "session", "generation_id": "unread", "transcript_path": str(path)}
    submitted = int(datetime(2026, 12, 11, 6, 20, 10, tzinfo=UTC).timestamp()) * 10**9
    monkeypatch.setattr("memu.hosts.cursor.submissions.time.time_ns", lambda: submitted)
    _cursor_session(tmp_path, "session", rewrite, 2000)
    record_prompt(delayed, event, "Use Bun.")
    _cursor_session(tmp_path, "session", [*rewrite, *unread], 3000)
    receipt = finish_prompt(delayed, {**event, "status": "completed"})
    assert receipt is not None

    _cursor_session(tmp_path, "session", [*rewrite, *unread], 3500)
    for _ in range(2):
        assert prepare_transcripts(source, out, manifest, 1, pending) == 0
        pending.replace(manifest)
        old = json.loads(saved)[source.key(path)]
        current = json.loads(manifest.read_text())[source.key(path)]
        assert current["content_sha256"] == old["content_sha256"]
        assert current["handled_turns"] == old["handled_turns"]

    target = tmp_path / ".cursor-submissions" / receipt.parent.name / receipt.name
    target.parent.mkdir(parents=True)
    receipt.replace(target)
    _cursor_session(tmp_path, "session", [*rewrite, *unread, *followup], 4000)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    assert (out / "1.jsonl").read_text().splitlines() == [_cursor_output(row) for row in unread[:2] + followup[:2]]
    pending.replace(manifest)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0


@pytest.mark.parametrize(("minute", "hooked"), [(20, True), (21, False)])
@pytest.mark.parametrize("old_reply_complete", [True, False])
def test_cursor_ambiguous_rewrite_allows_later_turn_without_replaying_old_reply(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, minute: int, *, hooked: bool, old_reply_complete: bool
) -> None:
    from datetime import UTC, datetime

    initial = _timestamped_cursor_turn(18, "Use npm.", "npm is the default.")
    removed = _timestamped_cursor_turn(19, "Keep package-lock.json.", "Noted.")
    rewrite = _timestamped_cursor_turn(20, "Review the toolchain.", "Noted.")
    older = _timestamped_cursor_turn(20, "Use pnpm.", "pnpm was the default.")
    newer = _timestamped_cursor_turn(minute, "Use Bun.", "Bun is the default.")
    path = _cursor_session(tmp_path, "session", [*initial, *removed], 1000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))

    def prepare(max_jobs: int = 1) -> int:
        return prepare_transcripts(source, out, manifest, max_jobs, pending)

    assert prepare() == 1
    pending.replace(manifest)
    delayed = tmp_path / "delayed"
    event = {"conversation_id": "session", "transcript_path": str(path)}
    earlier = {**event, "generation_id": "earlier"}
    newer_event = {**event, "generation_id": "newer"}
    _cursor_session(tmp_path, "session", rewrite, 2000)
    earlier_ns = int(datetime(2026, 12, 11, 6, 20, 2, tzinfo=UTC).timestamp()) * 10**9
    monkeypatch.setattr("memu.hosts.cursor.submissions.time.time_ns", lambda: earlier_ns)
    record_prompt(delayed, earlier, "Use pnpm.")
    _cursor_session(tmp_path, "session", [*rewrite, *older], 3000)
    receipt = finish_prompt(delayed, {**earlier, "status": "completed"})
    assert receipt is not None
    visible_older = older if old_reply_complete else older[:2]
    _cursor_session(tmp_path, "session", [*rewrite, *visible_older], 3500)
    assert prepare() == 0
    pending.replace(manifest)

    # A third slot at the same minute still has no proof of order once the
    # old prefix was replaced. Persisting the cursor must not consume it.
    unknown = _timestamped_cursor_turn(20, "Use Yarn.", "Yarn was the default.")
    _cursor_session(tmp_path, "session", [*rewrite, *visible_older, *unknown], 3750)
    assert prepare() == 0
    pending.replace(manifest)

    newer_ns = int(datetime(2026, 12, 11, 6, minute, 30, tzinfo=UTC).timestamp()) * 10**9
    monkeypatch.setattr("memu.hosts.cursor.submissions.time.time_ns", lambda: newer_ns)
    if hooked:
        record_prompt(tmp_path, newer_event, "Use Bun.")
    _cursor_session(tmp_path, "session", [*rewrite, *visible_older, *newer], 4000)
    if hooked:
        assert finish_prompt(tmp_path, {**newer_event, "status": "completed"}) is not None
    committed = manifest.read_text()
    assert prepare(0) == 0
    assert pending.read_text() == committed
    for _ in range(2):
        assert prepare() == 1
        assert (out / "1.jsonl").read_text().splitlines() == [_cursor_output(row) for row in newer[:2]]
    pending.replace(manifest)

    # Deliver the same old turn again, now at the end of the rewritten log.
    _cursor_session(tmp_path, "session", [*newer, *older], 5000)
    assert prepare() == 0
    pending.replace(manifest)
    target = tmp_path / ".cursor-submissions" / receipt.parent.name / receipt.name
    target.parent.mkdir(parents=True, exist_ok=True)
    receipt.replace(target)
    assert prepare() == 0
    pending.replace(manifest)

    # The user can still deliberately switch back with a newer submission.
    later = {**event, "generation_id": "switch-back"}
    monkeypatch.setattr("memu.hosts.cursor.submissions.time.time_ns", lambda: newer_ns + 15 * 10**9)
    if hooked:
        # Cursor may drop the last delivered prompt before writing the edit.
        # An exact submit time is still enough to prove the user's intent.
        _cursor_session(tmp_path, "session", older, 5500)
    record_prompt(tmp_path, later, "Use pnpm.")
    explicit = _timestamped_cursor_turn(minute, "Use pnpm.", "pnpm is the new default.")
    _cursor_session(tmp_path, "session", explicit, 6000)
    assert finish_prompt(tmp_path, {**later, "status": "completed"}) is not None
    assert prepare() == 1
    assert (out / "1.jsonl").read_text().splitlines() == [_cursor_output(row) for row in explicit[:2]]
    pending.replace(manifest)
    assert prepare() == 0


def test_cursor_defers_an_unconfirmed_rewrite_seen_with_a_confirmed_followup(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime

    original = _timestamped_cursor_turn(20, "Use npm.", "Noted.")
    older = _timestamped_cursor_turn(20, "Use pnpm.", "pnpm was the default.")
    newer = _timestamped_cursor_turn(20, "Use Bun.", "Bun is the default.")
    path = _cursor_session(tmp_path, "session", original, 1000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    pending.replace(manifest)

    submitted = int(datetime(2026, 12, 11, 6, 20, 30, tzinfo=UTC).timestamp()) * 10**9
    monkeypatch.setattr("memu.hosts.cursor.submissions.time.time_ns", lambda: submitted)
    event = {"conversation_id": "session", "transcript_path": str(path), "generation_id": "new"}
    record_prompt(tmp_path, event, "Use Bun.")
    _cursor_session(tmp_path, "session", [*older, *newer], 2000)
    assert finish_prompt(tmp_path, {**event, "status": "completed"}) is not None
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    assert (out / "1.jsonl").read_text().splitlines() == [_cursor_output(row) for row in newer[:2]]
    pending.replace(manifest)

    _cursor_session(tmp_path, "session", [*older, *newer, *older], 3000)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("earlier_branch", [False, True])
def test_cursor_reads_same_minute_append_after_confirmed_rewrite(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, *, streaming: bool, earlier_branch: bool
) -> None:
    from datetime import UTC, datetime

    original = _timestamped_cursor_turn(18, "Use npm.", "Noted.")
    older = _timestamped_cursor_turn(20, "Use pnpm.", "pnpm was the default.")
    rewrite = _timestamped_cursor_turn(19, "Check the setup.", "I checked it.") if earlier_branch else []
    correction = _timestamped_cursor_turn(20, "Use Bun.", "Bun is the default.")
    followup = _timestamped_cursor_turn(20, "Keep bun.lock.", "I will keep bun.lock.")
    path = _cursor_session(tmp_path, "session", original, 1000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    pending.replace(manifest)

    _cursor_session(tmp_path, "session", [*rewrite, *older], 2000)
    submitted = int(datetime(2026, 12, 11, 6, 20, 10, tzinfo=UTC).timestamp()) * 10**9
    monkeypatch.setattr("memu.hosts.cursor.submissions.time.time_ns", lambda: submitted)
    event = {"conversation_id": "session", "transcript_path": str(path), "generation_id": "correction"}
    record_prompt(tmp_path, event, "Use Bun.")
    # The old turn was already visible at submit time. It can reappear after
    # the confirmed turn, where its position alone would look like an append.
    _cursor_session(
        tmp_path, "session", [*rewrite, *correction, *older, *(followup[:2] if streaming else followup)], 3000
    )
    assert finish_prompt(tmp_path, {**event, "status": "completed"}) is not None
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    expected = correction[:2] if streaming else correction[:2] + followup[:2]
    assert (out / "1.jsonl").read_text().splitlines() == [_cursor_output(row) for row in expected]
    pending.replace(manifest)

    if streaming:
        # The earlier prepare must leave enough of the cursor to recover the
        # user prompt as well as its reply once the end marker arrives.
        assert prepare_transcripts(source, out, manifest, 1, pending) == 0
        pending.replace(manifest)
        _cursor_session(tmp_path, "session", [*rewrite, *correction, *older, *followup], 4000)
        assert prepare_transcripts(source, out, manifest, 1, pending) == 1
        assert (out / "1.jsonl").read_text().splitlines() == [_cursor_output(row) for row in followup[:2]]
        pending.replace(manifest)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0


def test_cursor_keeps_streaming_append_pending_when_old_reply_reappears(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime

    initial = _timestamped_cursor_turn(18, "Use npm.", "Noted.")
    older = _timestamped_cursor_turn(20, "Use pnpm.", "pnpm was the default.")
    correction = _timestamped_cursor_turn(20, "Use Bun.", "Bun is the default.")
    partial = _timestamped_cursor_turn(20, "Keep bun.lock.", "Let me check.")
    completed = _timestamped_cursor_turn(20, "Keep bun.lock.", "I will keep bun.lock.")
    path = _cursor_session(tmp_path, "session", initial, 1000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    pending.replace(manifest)

    _cursor_session(tmp_path, "session", older, 2000)
    stamp = int(datetime(2026, 12, 11, 6, 20, 10, tzinfo=UTC).timestamp()) * 10**9
    monkeypatch.setattr("memu.hosts.cursor.submissions.time.time_ns", lambda: stamp)
    event = {"conversation_id": "session", "transcript_path": str(path), "generation_id": "correction"}
    record_prompt(tmp_path, event, "Use Bun.")
    _cursor_session(tmp_path, "session", [*older, *correction, *partial[:2]], 3000)
    assert finish_prompt(tmp_path, {**event, "status": "completed"}) is not None
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    assert (out / "1.jsonl").read_text().splitlines() == [_cursor_output(row) for row in correction[:2]]
    pending.replace(manifest)

    # A replay at the end of the file is not the latest readable turn.
    _cursor_session(tmp_path, "session", [*older, *correction, *partial[:2], *older], 4000)
    saved = json.loads(manifest.read_text())[source.key(path)]
    for _ in range(2):
        assert prepare_transcripts(source, out, manifest, 1, pending) == 0
        pending.replace(manifest)
        checkpoint = json.loads(manifest.read_text())[source.key(path)]
        assert checkpoint["content_sha256"] == saved["content_sha256"]
        assert checkpoint["handled_turns"] == saved["handled_turns"]

    _cursor_session(tmp_path, "session", [*older, *correction, *completed, *older], 5000)
    assert prepare_transcripts(source, out, manifest, 0, pending) == 0
    assert pending.read_text() == manifest.read_text()
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    assert (out / "1.jsonl").read_text().splitlines() == [_cursor_output(row) for row in completed[:2]]
    pending.replace(manifest)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0


@pytest.mark.parametrize("newer_minute", [20, 21])
@pytest.mark.parametrize(
    ("followup_position", "tail_position"), [(None, 1), ("before_late_reply", 2), ("after_late_reply", 3)]
)
def test_cursor_stages_reversed_replies_in_submission_order(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    newer_minute: int,
    followup_position: str | None,
    tail_position: int,
) -> None:
    from datetime import UTC, datetime

    original = _timestamped_cursor_turn(18, "Use npm.", "Noted.")
    older = _timestamped_cursor_turn(20, "Use pnpm.", "pnpm was the default.")
    newer = _timestamped_cursor_turn(newer_minute, "Use Bun.", "Bun is the default.")
    path = _cursor_session(tmp_path, "session", original, 1000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    pending.replace(manifest)

    def submit(generation: str, minute: int, second: int, prompt: str) -> dict[str, str]:
        stamp = int(datetime(2026, 12, 11, 6, minute, second, tzinfo=UTC).timestamp()) * 10**9
        monkeypatch.setattr("memu.hosts.cursor.submissions.time.time_ns", lambda: stamp)
        event = {"conversation_id": "session", "transcript_path": str(path), "generation_id": generation}
        record_prompt(tmp_path, event, prompt)
        return event

    old_event = submit("old", 20, 2, "Use pnpm.")
    new_event = submit("new", newer_minute, 15, "Use Bun.")
    followup = _timestamped_cursor_turn(newer_minute, "Use Yarn instead.", "Yarn is the new default.")
    visible_followup = followup if followup_position else []
    suffix = older + visible_followup if followup_position == "after_late_reply" else visible_followup + older
    _cursor_session(tmp_path, "session", [*newer, *suffix], 2000)
    for event in (new_event, old_event):
        assert finish_prompt(tmp_path, {**event, "status": "completed"}) is not None

    for _ in range(2):
        assert prepare_transcripts(source, out, manifest, 1, pending) == 1
        expected = [_cursor_output(row) for row in older[:2] + newer[:2] + visible_followup[:2]]
        assert (out / "1.jsonl").read_text().splitlines() == expected
        assert (out / "1_full.jsonl").read_text().splitlines() == expected
        checkpoint = json.loads(pending.read_text())[source.key(path)]
        assert checkpoint["unnumbered_tail"]["position"] == tail_position
    pending.replace(manifest)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0
    pending.replace(manifest)
    _cursor_session(tmp_path, "session", [*newer, *suffix, *older], 3000)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0


def test_cursor_rejects_late_submission_when_delivered_prompt_was_removed(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime

    first = _timestamped_cursor_turn(18, "Use npm.", "Noted.")
    older = _timestamped_cursor_turn(20, "Use pnpm.", "pnpm was the default.")
    correction = _timestamped_cursor_turn(20, "Use Bun.", "Bun is the default.")
    path = _cursor_session(tmp_path, "session", first, 1000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    pending.replace(manifest)

    start = int(datetime(2026, 12, 11, 6, 20, tzinfo=UTC).timestamp()) * 10**9
    event = {"conversation_id": "session", "transcript_path": str(path)}
    old_event = {**event, "generation_id": "old"}
    monkeypatch.setattr("memu.hosts.cursor.submissions.time.time_ns", lambda: start + 2 * 10**9)
    record_prompt(tmp_path, old_event, "Use pnpm.")
    _cursor_session(tmp_path, "session", [*first, *correction], 2000)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    assert (out / "1.jsonl").read_text().splitlines() == [_cursor_output(row) for row in correction[:2]]
    pending.replace(manifest)

    _cursor_session(tmp_path, "session", older, 3000)
    assert finish_prompt(tmp_path, {**old_event, "status": "completed"}) is not None
    for _ in range(2):
        assert prepare_transcripts(source, out, manifest, 1, pending) == 0
        pending.replace(manifest)

    # A genuine same-minute edit can still remove the anchor, but its
    # before-submit snapshot proves that it saw the correction.
    _cursor_session(tmp_path, "session", [*first, *correction], 4000)
    new_event = {**event, "generation_id": "new"}
    monkeypatch.setattr("memu.hosts.cursor.submissions.time.time_ns", lambda: start + 50 * 10**9)
    record_prompt(tmp_path, new_event, "Switch back to pnpm.")
    explicit = _timestamped_cursor_turn(20, "Switch back to pnpm.", "pnpm is the new default.")
    _cursor_session(tmp_path, "session", explicit, 5000)
    assert finish_prompt(tmp_path, {**new_event, "status": "completed"}) is not None
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    assert (out / "1.jsonl").read_text().splitlines() == [_cursor_output(row) for row in explicit[:2]]
    pending.replace(manifest)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0


def test_cursor_migrates_unnumbered_checkpoint_and_recovers_two_appends(tmp_path: pathlib.Path) -> None:
    original = _timestamped_cursor_turn(20, "Use npm.", "Noted.")
    rewrite = _timestamped_cursor_turn(20, "Use pnpm.", "Noted.")
    complete = _timestamped_cursor_turn(21, "Use Bun.", "Bun is the new default.")
    streaming = _timestamped_cursor_turn(22, "Keep bun.lock.", "I will keep it.")
    path = _cursor_session(tmp_path, "session", original, 1000)
    source = CursorTranscriptSource(tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    legacy = json.loads(pending.read_text(encoding="utf-8"))
    del legacy[source.key(path)]["unnumbered_tail"]
    manifest.write_text(json.dumps(legacy), encoding="utf-8")
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0
    pending.replace(manifest)
    assert json.loads(manifest.read_text(encoding="utf-8"))[source.key(path)]["unnumbered_tail"]

    _cursor_session(tmp_path, "session", [*rewrite, *complete, *streaming[:2]], 2000)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    assert (out / "1.jsonl").read_text(encoding="utf-8").splitlines() == [_cursor_output(row) for row in complete[:2]]
    pending.replace(manifest)

    _cursor_session(tmp_path, "session", [*rewrite, *complete, *streaming], 3000)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    assert (out / "1.jsonl").read_text(encoding="utf-8").splitlines() == [_cursor_output(row) for row in streaming[:2]]
    pending.replace(manifest)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0


@pytest.mark.parametrize("older_minute", [19, 20])
@pytest.mark.parametrize("with_old_receipt", [False, True])
def test_cursor_drops_late_unnumbered_revision_after_unhooked_append(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, older_minute: int, *, with_old_receipt: bool
) -> None:
    from datetime import UTC, datetime

    baseline = _timestamped_cursor_turn(18, "Use npm.", "Noted.")
    older = _timestamped_cursor_turn(older_minute, "Use pnpm.", "pnpm is the default.")
    newest = _timestamped_cursor_turn(20, "Use Bun.", "Bun is the new default.")
    path = _cursor_session(tmp_path, "session", baseline, 1000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    pending.replace(manifest)

    event = {"conversation_id": "session", "transcript_path": str(path)}
    older_event = {**event, "generation_id": "older"}
    older_ns = int(datetime(2026, 12, 11, 6, older_minute, 5, tzinfo=UTC).timestamp()) * 10**9
    monkeypatch.setattr("memu.hosts.cursor.submissions.time.time_ns", lambda: older_ns)
    if with_old_receipt:
        record_prompt(tmp_path, older_event, "Use pnpm.")
        finish_prompt(tmp_path, {**older_event, "status": "completed"})

    _cursor_session(tmp_path, "session", [*baseline, *newest], 2000)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    assert (out / "1.jsonl").read_text(encoding="utf-8").splitlines() == [_cursor_output(row) for row in newest[:2]]
    pending.replace(manifest)

    for visible in ([*older, *newest], [*older, *newest, *older]):
        _cursor_session(tmp_path, "session", visible, 3000)
        assert prepare_transcripts(source, out, manifest, 1, pending) == 0
        pending.replace(manifest)

    if older_minute == 20:
        repeated = _timestamped_cursor_turn(20, "Use pnpm.", "New reply to the repeated question.")
        _cursor_session(tmp_path, "session", [*older, *newest, *older, *repeated], 3500)
        assert prepare_transcripts(source, out, manifest, 1, pending) == 1
        assert (out / "1.jsonl").read_text(encoding="utf-8").splitlines() == [
            _cursor_output(row) for row in repeated[:2]
        ]
        # Exercise a later edit from the Bun checkpoint as well.

    # A new user submission can deliberately edit the same old slot, even in
    # the same minute as Bun. The before-submit snapshot already includes Bun.
    new_event = {**event, "generation_id": "new"}
    new_ns = int(datetime(2026, 12, 11, 6, 20, 40, tzinfo=UTC).timestamp()) * 10**9
    monkeypatch.setattr("memu.hosts.cursor.submissions.time.time_ns", lambda: new_ns)
    record_prompt(tmp_path, new_event, "Switch back to pnpm.")
    explicit = _timestamped_cursor_turn(20, "Switch back to pnpm.", "The new default is pnpm.")
    _cursor_session(tmp_path, "session", [*explicit, *newest], 4000)
    finish_prompt(tmp_path, {**new_event, "status": "completed"})
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    assert (out / "1.jsonl").read_text(encoding="utf-8").splitlines() == [_cursor_output(row) for row in explicit[:2]]
    pending.replace(manifest)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0


def test_cursor_committed_later_history_does_not_retire_a_new_edit(tmp_path: pathlib.Path) -> None:
    original = _cursor_turn("Cedar uses npm.", "Noted.")
    later_history = _cursor_turn("Save the release checklist.", "Noted.")
    edited = _cursor_turn("Use pnpm.", "The default is now pnpm.")
    path = _cursor_session(tmp_path, "session", [*original, *later_history], 1000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    pending.replace(manifest)

    event = {"conversation_id": "session", "generation_id": "edit", "transcript_path": str(path)}
    record_prompt(tmp_path, event, "Use pnpm.")
    _cursor_session(tmp_path, "session", [*edited[:2], *later_history], 2000)
    finish_prompt(tmp_path, {**event, "status": "completed"})
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0
    pending.replace(manifest)

    _cursor_session(tmp_path, "session", [*edited, *later_history], 3000)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    assert (out / "1.jsonl").read_text(encoding="utf-8").splitlines() == [_cursor_output(row) for row in edited[:2]]
    pending.replace(manifest)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0


def test_cursor_late_stop_does_not_replay_a_committed_turn(tmp_path: pathlib.Path) -> None:
    first = _cursor_turn("Use Yarn.", "Noted.")
    appended = _cursor_turn("Use npm now.", "Noted.")
    path = _cursor_session(tmp_path, "session", first, 1000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    pending.replace(manifest)
    event = {"conversation_id": "session", "generation_id": "append", "transcript_path": str(path)}
    record_prompt(tmp_path, event, "Use npm now.")
    _cursor_session(tmp_path, "session", [*first, *appended], 2000)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    pending.replace(manifest)
    finish_prompt(tmp_path, {**event, "status": "completed"})

    for _ in range(3):
        assert prepare_transcripts(source, out, manifest, 1, pending) == 0
        pending.replace(manifest)


def test_cursor_can_append_an_answer_before_its_delayed_stop(tmp_path: pathlib.Path) -> None:
    first = _cursor_turn("Use Yarn.", "Noted.")
    appended = _cursor_turn("Use npm now.", "Noted.")
    path = _cursor_session(tmp_path, "session", first, 1000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    pending.replace(manifest)
    event = {"conversation_id": "session", "generation_id": "append", "transcript_path": str(path)}
    record_prompt(tmp_path, event, "Use npm now.")
    _cursor_session(tmp_path, "session", [*first, appended[0]], 2000)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    pending.replace(manifest)

    _cursor_session(tmp_path, "session", [*first, *appended], 3000)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    assert (out / "1.jsonl").read_text(encoding="utf-8").splitlines() == [_line(appended[1])]
    pending.replace(manifest)
    finish_prompt(tmp_path, {**event, "status": "completed"})
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0


def test_cursor_same_text_edit_delivers_only_the_changed_turn(tmp_path: pathlib.Path) -> None:
    prompt = "Remember the current release day."
    first = _cursor_turn(f"<timestamp>test</timestamp>\n<user_query>\n[t0u]\n{prompt}\n</user_query>", "Monday.")
    original = _cursor_turn("Keep Monday.", "Noted.")
    amended = _cursor_turn(f"<timestamp>test</timestamp>\n<user_query>\n[t1u]\n{prompt}\n</user_query>", "Friday.")
    path = _cursor_session(tmp_path, "session", [*first, *original], 1000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    pending.replace(manifest)
    event = {"conversation_id": "session", "generation_id": "edit", "transcript_path": str(path)}
    record_prompt(tmp_path, event, prompt)
    _cursor_session(tmp_path, "session", [*first, *amended], 2000)
    finish_prompt(tmp_path, {**event, "status": "completed"})

    for _ in range(2):
        assert prepare_transcripts(source, out, manifest, 1, pending) == 1
        assert (out / "1.jsonl").read_text(encoding="utf-8").splitlines() == [
            _cursor_output(row) for row in amended[:2]
        ]
    pending.replace(manifest)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0


def test_cursor_late_edit_is_processed_before_the_later_correction(tmp_path: pathlib.Path) -> None:
    original = [*_cursor_turn("Use npm.", "Noted."), *_cursor_turn("Use Yarn.", "Noted.")]
    first = _cursor_turn("Use pnpm.", "Noted.")
    second = _cursor_turn("Use Bun.", "Noted.")
    path = _cursor_session(tmp_path, "session", original, 1000)
    _cursor_session(tmp_path, "quiet", _cursor_turn("Quiet chat.", "Noted."), 4000)
    source = CursorTranscriptSource(tmp_path, submissions_base=tmp_path)
    out, manifest, pending = (tmp_path / key for key in ("out", "manifest.json", "pending.json"))
    assert prepare_transcripts(source, out, manifest, 2, pending) == 2
    pending.replace(manifest)
    event = {"conversation_id": "session", "transcript_path": str(path)}
    older = {**event, "generation_id": "first"}
    newer = {**event, "generation_id": "second"}
    record_prompt(tmp_path, older, "Use pnpm.")
    _cursor_session(tmp_path, "session", [*first, *original[3:]], 2000)
    record_prompt(tmp_path, newer, "Use Bun.")
    _cursor_session(tmp_path, "session", [*first, *second], 3000)
    finish_prompt(tmp_path, {**newer, "status": "completed"})
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0
    pending.replace(manifest)

    finish_prompt(tmp_path, {**older, "status": "completed"})
    assert prepare_transcripts(source, out, manifest, 1, pending) == 1
    assert (out / "1.jsonl").read_text(encoding="utf-8").splitlines() == [_line(row) for row in first[:2] + second[:2]]
    pending.replace(manifest)
    assert prepare_transcripts(source, out, manifest, 1, pending) == 0


# ── OpenClaw ───────────────────────────────────────────────────────────────────


def test_openclaw_classify() -> None:
    source = OpenClawTranscriptSource()
    user = {"type": "message", "timestamp": 1752537600000, "message": {"role": "user", "content": "hi"}}
    assistant = {"type": "message", "message": {"role": "assistant", "content": [{"type": "text", "text": "hey"}]}}
    tool = {"type": "message", "message": {"role": "toolResult", "content": [{"type": "text", "text": "ok"}]}}
    header = {"type": "session", "id": "s1", "cwd": "/home/user/proj"}
    compaction = {"type": "compaction", "firstKeptEntryId": "e9"}
    assert source.classify(_line(user)) is RecordKind.MESSAGE
    assert source.classify(_line(assistant)) is RecordKind.MESSAGE
    assert source.classify(_line(tool)) is RecordKind.TOOL
    assert source.classify(_line(header)) is RecordKind.OTHER
    assert source.classify(_line(compaction)) is RecordKind.OTHER


def test_openclaw_sanitize_filters_known_runtime_fields_and_keeps_unknown_ones(tmp_path: pathlib.Path) -> None:
    source = OpenClawTranscriptSource()
    record = {
        "type": "message",
        "id": "entry-id",
        "parentId": "parent-id",
        "timestamp": "2026-09-01T00:00:00Z",
        "futureTopLevel": "preserved",
        "message": {
            "role": "assistant",
            "timestamp": "2026-09-01T00:00:00Z",
            "api": "private-api",
            "provider": "private-provider",
            "model": "private-model",
            "usage": {"input": 1},
            "stopReason": "toolUse",
            "responseId": "private-response",
            "idempotencyKey": "private-key",
            "__openclaw": {"private": True},
            "openclawDeliveryMirror": {"private": True},
            "futureMessageField": "preserved",
            "content": [
                {"type": "text", "text": "hello", "textSignature": "private", "futureTextField": "preserved"},
                {
                    "type": "toolCall",
                    "id": "call-id",
                    "name": "exec",
                    "arguments": {"command": "pwd"},
                    "partialArgs": "private",
                    "futureToolField": "preserved",
                },
            ],
        },
    }

    assert json.loads(source.sanitize(tmp_path / "session.jsonl", _line(record))) == {
        "type": "message",
        "futureTopLevel": "preserved",
        "message": {
            "role": "assistant",
            "futureMessageField": "preserved",
            "content": [
                {"type": "text", "text": "hello", "futureTextField": "preserved"},
                {
                    "type": "toolCall",
                    "id": "call-id",
                    "name": "exec",
                    "arguments": {"command": "pwd"},
                    "futureToolField": "preserved",
                },
            ],
        },
    }


def test_openclaw_prepare_sanitizes_stored_output_without_changing_cursor(tmp_path: pathlib.Path) -> None:
    entry = {
        "type": "message",
        "id": "entry-id",
        "parentId": "parent-id",
        "timestamp": "2026-09-01T00:00:00Z",
        "message": {
            "role": "toolResult",
            "timestamp": "2026-09-01T00:00:00Z",
            "toolCallId": "call-id",
            "toolName": "exec",
            "isError": False,
            "details": {"cwd": "/private", "exitCode": 0},
            "content": [{"type": "text", "text": "ok", "textSignature": "private"}],
        },
    }
    _openclaw_store(tmp_path, "main", {"s1": [(0, entry, 1_788_220_800_000)]})
    source = OpenClawTranscriptSource(tmp_path)

    prepared, out_dir, pending = _prepare_openclaw(source, tmp_path, {})

    assert prepared == 1
    assert (out_dir / "1.jsonl").read_text(encoding="utf-8") == "\n"
    assert [json.loads(line) for line in (out_dir / "1_full.jsonl").read_text(encoding="utf-8").splitlines()] == [
        {
            "type": "message",
            "message": {
                "role": "toolResult",
                "toolCallId": "call-id",
                "toolName": "exec",
                "isError": False,
                "content": [{"type": "text", "text": "ok"}],
            },
        }
    ]
    assert pending["main/sessions/s1.jsonl"] == {
        "container": "sqlite",
        "generation": "generation-s1",
        "lines": 1,
        "last_timestamp": "2026-09-01T00:00:00Z",
    }


def test_openclaw_timestamp_accepts_iso_and_epoch_millis() -> None:
    source = OpenClawTranscriptSource()
    iso = {"type": "message", "timestamp": "2026-07-15T00:00:00Z", "message": {"role": "user", "content": "hi"}}
    millis = {"type": "message", "timestamp": 1752537600000, "message": {"role": "user", "content": "hi"}}
    assert source.timestamp(_line(iso)) == "2026-07-15T00:00:00Z"
    assert source.timestamp(_line(millis)) == "2025-07-15T00:00:00+00:00"


def test_openclaw_discovers_only_main_session_transcripts(tmp_path: pathlib.Path) -> None:
    """Trajectory sidecars hold trace events (all-OTHER: an empty transcript
    that still occupies a prepare slot and still spawns mining jobs); checkpoint
    sidecars re-emit turns the session file already has (the same conversation
    mined twice). On the surveyed live host, 51 of 60 discovered files were
    sidecars and 46 of 69 user-role messages were checkpoint duplicates."""
    sessions = tmp_path / "main" / "sessions"
    sessions.mkdir(parents=True)
    session = sessions / "a83c9e20-072d-4708-902a-47c596b14d55.jsonl"
    session.write_text('{"type":"message"}\n', encoding="utf-8")
    trajectory = sessions / "a83c9e20-072d-4708-902a-47c596b14d55.trajectory.jsonl"
    trajectory.write_text("{}\n", encoding="utf-8")
    checkpoint = sessions / "c22ca449-d54c-4dd0-89ee-17cbf7af90f0.checkpoint.20d27d05.jsonl"
    checkpoint.write_text("{}\n", encoding="utf-8")

    assert OpenClawTranscriptSource(tmp_path).discover() == [session]


# ── OpenClaw, SQLite session store ────────────────────────────────────────────
#
# Upstream moved transcripts out of the JSONL files into one database per agent.
# The fixtures below are the real schema (STRICT tables, the session_windows
# foreign key, the separate trajectory table) so that a future upstream change
# breaks the fixture rather than the pipeline.


def _openclaw_store(
    root: pathlib.Path,
    agent_id: str,
    events: dict[str, list[tuple[int, dict, int]]],
    *,
    empty_sessions: tuple[str, ...] = (),
    trajectory: tuple[str, ...] = (),
    generations: dict[str, str] | None = None,
    activity: dict[str, int] | None = None,
) -> pathlib.Path:
    """One agent's transcript database, in the layout OpenClaw writes it to.

    ``events`` maps session id to ``(seq, entry, created_at_millis)`` rows.
    """
    db = root / agent_id / "agent" / "openclaw-agent.sqlite"
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE session_windows (
          session_id TEXT PRIMARY KEY,
          session_key TEXT,
          reason TEXT,
          transcript_updated_at INTEGER
        ) STRICT;
        CREATE TABLE transcript_events (
          session_id TEXT NOT NULL,
          seq INTEGER NOT NULL,
          event_json TEXT NOT NULL,
          created_at INTEGER NOT NULL,
          PRIMARY KEY (session_id, seq),
          FOREIGN KEY (session_id) REFERENCES "session_windows"(session_id) ON DELETE CASCADE
        ) STRICT;
        CREATE TABLE transcript_rewrite_watermarks (
          session_id TEXT NOT NULL PRIMARY KEY,
          generation TEXT NOT NULL,
          updated_at INTEGER NOT NULL,
          FOREIGN KEY (session_id) REFERENCES "session_windows"(session_id) ON DELETE CASCADE
        ) STRICT;
        CREATE TABLE trajectory_runtime_events (
          session_id TEXT NOT NULL,
          seq INTEGER NOT NULL,
          event_json TEXT NOT NULL,
          created_at INTEGER NOT NULL,
          PRIMARY KEY (session_id, seq)
        ) STRICT;
        """
    )
    if generations is None:
        generations = {session_id: f"generation-{session_id}" for session_id in events}
    activity = activity or {}
    for session_id in (*events, *empty_sessions, *trajectory):
        rows = events.get(session_id, [])
        fallback_activity = max((created_at for _, _, created_at in rows), default=None)
        conn.execute(
            "INSERT OR IGNORE INTO session_windows "
            "(session_id, session_key, reason, transcript_updated_at) VALUES (?, ?, NULL, ?)",
            (session_id, f"agent:{agent_id}:main", activity.get(session_id, fallback_activity)),
        )
    for session_id, rows in events.items():
        conn.executemany(
            "INSERT INTO transcript_events (session_id, seq, event_json, created_at) VALUES (?, ?, ?, ?)",
            [(session_id, seq, json.dumps(entry), created_at) for seq, entry, created_at in rows],
        )
    for session_id, generation in generations.items():
        conn.execute(
            "INSERT INTO transcript_rewrite_watermarks (session_id, generation, updated_at) VALUES (?, ?, ?)",
            (session_id, generation, activity.get(session_id, 1785377019307)),
        )
    for session_id in trajectory:
        conn.execute(
            "INSERT INTO trajectory_runtime_events (session_id, seq, event_json, created_at) VALUES (?, 0, ?, ?)",
            (session_id, json.dumps({"type": "trace"}), 1785377019307),
        )
    conn.commit()
    conn.close()
    return db


def _openclaw_turn(role: str, text: str) -> dict:
    return {"type": "message", "id": text, "message": {"role": role, "content": text}}


def test_openclaw_discovers_stored_sessions_most_recent_first(tmp_path: pathlib.Path) -> None:
    _openclaw_store(
        tmp_path,
        "main",
        {
            "older": [(0, _openclaw_turn("user", "first"), 1785308110945)],
            "newer": [(0, _openclaw_turn("user", "second"), 1785379402605)],
        },
    )
    source = OpenClawTranscriptSource(tmp_path)

    assert source.exists()
    assert [source.key(path) for path in source.discover()] == [
        "main/sessions/newer.jsonl",
        "main/sessions/older.jsonl",
    ]


def test_openclaw_stored_session_keeps_the_legacy_cursor_key(tmp_path: pathlib.Path) -> None:
    """The upgrade must not re-mine anything. The legacy file name *was* the
    session id, so a stored session is addressed exactly as its file was — a
    session mined to N records as a file resumes at N+1 as rows, with no manifest
    migration and no flag day."""
    session_id = "a83c9e20-072d-4708-902a-47c596b14d55"
    _openclaw_store(tmp_path, "main", {session_id: [(0, _openclaw_turn("user", "hi"), 1785308110945)]})

    (path,) = OpenClawTranscriptSource(tmp_path).discover()
    assert OpenClawTranscriptSource(tmp_path).key(path) == f"main/sessions/{session_id}.jsonl"


def test_openclaw_reads_stored_events_in_sequence_order(tmp_path: pathlib.Path) -> None:
    """``event_json`` is the entry verbatim — the same string that was one line
    of the file — so classify() needs no container-specific branch."""
    _openclaw_store(
        tmp_path,
        "main",
        {
            "s1": [
                (0, {"type": "session", "id": "s1", "cwd": "/w"}, 1785308110945),
                (1, _openclaw_turn("user", "delete the temp files"), 1785308110946),
                (2, _openclaw_turn("assistant", "on it"), 1785308110947),
                (3, _openclaw_turn("toolResult", "removed 3 files"), 1785308110948),
                (4, {"type": "reset", "reason": "new", "firstKeptEntryId": "e9"}, 1785308110949),
            ]
        },
    )
    source = OpenClawTranscriptSource(tmp_path)
    (path,) = source.discover()

    records = source.read_records(path)
    assert [source.classify(record) for record in records] == [
        RecordKind.OTHER,  # session header
        RecordKind.MESSAGE,  # user turn
        RecordKind.MESSAGE,  # assistant turn
        RecordKind.TOOL,  # tool output
        RecordKind.OTHER,  # reset marker
    ]
    assert json.loads(records[1])["message"]["content"] == "delete the temp files"


def test_openclaw_merges_both_shapes_on_one_time_scale(tmp_path: pathlib.Path) -> None:
    """A host that upgraded keeps its old files, so both shapes coexist — and
    they count time differently: the store in epoch *milliseconds*, files in
    st_mtime *seconds*. Compared raw, every stored session sorts ahead of every
    file and prepare's early stop then hides real sessions behind them."""
    _openclaw_store(tmp_path, "main", {"stored-old": [(0, _openclaw_turn("user", "a"), 1_600_000_000_000)]})
    legacy = tmp_path / "main" / "sessions" / "file-new.jsonl"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_text(_line(_openclaw_turn("user", "b")) + "\n", encoding="utf-8")
    os.utime(legacy, (1_700_000_000, 1_700_000_000))  # newer than the stored session

    source = OpenClawTranscriptSource(tmp_path)
    assert [source.key(path) for path in source.discover()] == [
        "main/sessions/file-new.jsonl",
        "main/sessions/stored-old.jsonl",
    ]


def test_openclaw_store_wins_over_a_leftover_file(tmp_path: pathlib.Path) -> None:
    """Same session in both containers is one conversation on one cursor key.
    The store is the live one; the file stopped being appended to at the upgrade."""
    session_id = "a83c9e20-072d-4708-902a-47c596b14d55"
    _openclaw_store(tmp_path, "main", {session_id: [(0, _openclaw_turn("user", "from the store"), 1785308110945)]})
    stale = tmp_path / "main" / "sessions" / f"{session_id}.jsonl"
    stale.parent.mkdir(parents=True, exist_ok=True)
    stale.write_text(_line(_openclaw_turn("user", "from the file")) + "\n", encoding="utf-8")

    source = OpenClawTranscriptSource(tmp_path)
    (path,) = source.discover()  # not two entries
    (record,) = source.read_records(path)
    assert json.loads(record)["message"]["content"] == "from the store"


def test_openclaw_reads_a_file_whose_session_is_not_in_the_store(tmp_path: pathlib.Path) -> None:
    """Mid-migration, or a file the import never took: the store exists but does
    not hold this session, so the file is still the only copy of it."""
    _openclaw_store(tmp_path, "main", {"imported": [(0, _openclaw_turn("user", "a"), 1785308110945)]})
    orphan = tmp_path / "main" / "sessions" / "never-imported.jsonl"
    orphan.parent.mkdir(parents=True, exist_ok=True)
    orphan.write_text(_line(_openclaw_turn("user", "only on disk")) + "\n", encoding="utf-8")

    source = OpenClawTranscriptSource(tmp_path)
    (path,) = [candidate for candidate in source.discover() if candidate.name == "never-imported.jsonl"]
    (record,) = source.read_records(path)
    assert json.loads(record)["message"]["content"] == "only on disk"


def test_openclaw_skips_sessions_with_no_transcript_events(tmp_path: pathlib.Path) -> None:
    """Grouping over the events themselves is what keeps empty sessions out of
    prepare's slots — the #533 failure, avoided by construction rather than by a
    name filter. Trajectory events cannot resurrect one: they live in their own
    table, unreachable from the one we select from."""
    _openclaw_store(
        tmp_path,
        "main",
        {"real": [(0, _openclaw_turn("user", "hi"), 1785308110945)]},
        empty_sessions=("slash-command-only",),
        trajectory=("trace-only",),
    )
    source = OpenClawTranscriptSource(tmp_path)

    assert [source.key(path) for path in source.discover()] == ["main/sessions/real.jsonl"]


def test_openclaw_skips_the_sqlite_import_archive(tmp_path: pathlib.Path) -> None:
    """``doctor`` moves imported legacy files here. Their turns are already being
    read out of the store under the pre-upgrade cursor key, so discovering them at
    their new path would re-mine the whole pre-upgrade history under a second key."""
    _openclaw_store(tmp_path, "main", {"imported": [(0, _openclaw_turn("user", "hi"), 1785308110945)]})
    archived = tmp_path / "main" / "session-sqlite-import-archive" / "imported.jsonl"
    archived.parent.mkdir(parents=True, exist_ok=True)
    archived.write_text(_line(_openclaw_turn("user", "hi")) + "\n", encoding="utf-8")

    source = OpenClawTranscriptSource(tmp_path)
    assert [source.key(path) for path in source.discover()] == ["main/sessions/imported.jsonl"]


def test_openclaw_discovers_every_agents_store(tmp_path: pathlib.Path) -> None:
    """One database per agent, so discovery is per agent directory."""
    _openclaw_store(tmp_path, "main", {"s-main": [(0, _openclaw_turn("user", "a"), 1785308110945)]})
    _openclaw_store(tmp_path, "second", {"s-second": [(0, _openclaw_turn("user", "b"), 1785379402605)]})

    source = OpenClawTranscriptSource(tmp_path)
    assert [source.key(path) for path in source.discover()] == [
        "second/sessions/s-second.jsonl",
        "main/sessions/s-main.jsonl",
    ]


def test_openclaw_opens_the_store_read_only(tmp_path: pathlib.Path) -> None:
    """The gateway and live sessions share this database in WAL mode — the
    bridging task must never take its write lock. As with Hermes, the path is
    percent-escaped into the URI: pasted in raw, a '%' would decode and a '#'
    would truncate it, silently dropping ?mode=ro."""
    import pytest

    weird = tmp_path / "pct %41 #frag"
    weird.mkdir()
    db = _openclaw_store(weird, "main", {"s1": [(0, _openclaw_turn("user", "hi"), 1785308110945)]})
    source = OpenClawTranscriptSource(weird)

    assert [source.key(path) for path in source.discover()] == ["main/sessions/s1.jsonl"]
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        source._connect(db).execute(
            "INSERT INTO transcript_events (session_id, seq, event_json, created_at) VALUES ('x', 0, '{}', 1)"
        )


def test_openclaw_unreadable_store_contributes_nothing_rather_than_raising(tmp_path: pathlib.Path) -> None:
    """prepare runs unattended on a schedule. A store that is corrupt, or on a
    schema this adapter does not recognize, has to degrade to "no sessions here" —
    a crash would stop mining silently until someone noticed. The legacy files
    beside it must still be read."""
    db = tmp_path / "main" / "agent" / "openclaw-agent.sqlite"
    db.parent.mkdir(parents=True)
    db.write_bytes(b"this is not a database")
    legacy = tmp_path / "main" / "sessions" / "still-here.jsonl"
    legacy.parent.mkdir(parents=True)
    legacy.write_text(_line(_openclaw_turn("user", "hi")) + "\n", encoding="utf-8")

    source = OpenClawTranscriptSource(tmp_path)
    assert [source.key(path) for path in source.discover()] == ["main/sessions/still-here.jsonl"]
    assert source.read_records(legacy) == [_line(_openclaw_turn("user", "hi"))]


def test_openclaw_failed_stored_session_read_does_not_fall_back_to_virtual_file(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A database-held session has only a virtual legacy path. A read error is
    not an empty query result and must never try to open that nonexistent file."""
    _openclaw_store(tmp_path, "main", {"stored-only": [(0, _openclaw_turn("user", "hi"), 1785308110945)]})
    source = OpenClawTranscriptSource(tmp_path)
    (session,) = source.discover()
    monkeypatch.setattr(
        source,
        "_connect",
        lambda db: (_ for _ in ()).throw(sqlite3.OperationalError("database is locked")),
    )

    with pytest.raises(TranscriptReadError, match="database is locked"):
        source.read_records(session)


def test_openclaw_prepare_warns_and_continues_after_stored_session_read_error(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """One transient SQLite failure must not crash unattended prepare or trigger
    the early stop before a healthy older session."""
    _openclaw_store(
        tmp_path,
        "main",
        {
            "broken-new": [(0, _openclaw_turn("user", "broken"), 1_800_000_000_000)],
            "healthy-old": [(0, _openclaw_turn("user", "healthy"), 1_700_000_000_000)],
        },
    )
    source = OpenClawTranscriptSource(tmp_path)
    query = source._query

    def fail_one_session(db: pathlib.Path, sql: str, *args: object) -> list[tuple]:
        if args == ("broken-new",):
            error = sqlite3.OperationalError("database is locked")
            raise TranscriptReadError(db, error) from error
        return query(db, sql, *args)

    monkeypatch.setattr(source, "_query", fail_one_session)
    out_dir = tmp_path / "out"

    prepared = prepare_transcripts(
        source,
        out_dir=out_dir,
        manifest_path=tmp_path / "manifest.json",
        max_jobs=10,
        pending_path=tmp_path / "pending.json",
    )

    assert prepared == 1
    assert "healthy" in (out_dir / "1.jsonl").read_text(encoding="utf-8")
    assert "broken-new" in caplog.text
    assert "database is locked" in caplog.text


def test_openclaw_missing_generation_is_a_recoverable_read_error(tmp_path: pathlib.Path) -> None:
    _openclaw_store(
        tmp_path,
        "main",
        {"s1": [(0, _openclaw_turn("user", "hi"), 1785308110945)]},
        generations={},
    )
    source = OpenClawTranscriptSource(tmp_path)
    (session,) = source.discover()

    with pytest.raises(TranscriptReadError, match="missing transcript generation"):
        source.read_incremental(session, None)


def _prepare_openclaw(
    source: OpenClawTranscriptSource,
    tmp_path: pathlib.Path,
    manifest: dict[str, dict[str, object]],
) -> tuple[int, pathlib.Path, dict[str, dict[str, object]]]:
    manifest_path = tmp_path / "manifest.json"
    pending_path = tmp_path / "pending.json"
    out_dir = tmp_path / "out"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    prepared = prepare_transcripts(
        source,
        out_dir=out_dir,
        manifest_path=manifest_path,
        max_jobs=10,
        pending_path=pending_path,
    )
    return prepared, out_dir, json.loads(pending_path.read_text(encoding="utf-8"))


def test_openclaw_same_generation_emits_only_appended_rows(tmp_path: pathlib.Path) -> None:
    events = [(seq, _openclaw_turn("user", f"turn-{seq}"), 1785308110945 + seq) for seq in range(4)]
    _openclaw_store(tmp_path, "main", {"s1": events}, generations={"s1": "generation-1"})
    source = OpenClawTranscriptSource(tmp_path)

    prepared, out_dir, pending = _prepare_openclaw(
        source,
        tmp_path,
        {
            "main/sessions/s1.jsonl": {
                "container": "sqlite",
                "generation": "generation-1",
                "lines": 3,
                "last_timestamp": None,
            }
        },
    )

    assert prepared == 1
    assert "turn-3" in (out_dir / "1.jsonl").read_text(encoding="utf-8")
    assert "turn-2" not in (out_dir / "1.jsonl").read_text(encoding="utf-8")
    assert pending["main/sessions/s1.jsonl"]["generation"] == "generation-1"
    assert pending["main/sessions/s1.jsonl"]["lines"] == 4


def test_openclaw_generation_rotation_reoffers_rewritten_transcript(tmp_path: pathlib.Path) -> None:
    events = [(seq, _openclaw_turn("user", f"rewritten-{seq}"), 1785308110945 + seq) for seq in range(5)]
    _openclaw_store(tmp_path, "main", {"s1": events}, generations={"s1": "generation-2"})
    source = OpenClawTranscriptSource(tmp_path)

    prepared, out_dir, pending = _prepare_openclaw(
        source,
        tmp_path,
        {
            "main/sessions/s1.jsonl": {
                "container": "sqlite",
                "generation": "generation-1",
                "lines": 10,
                "last_timestamp": None,
            }
        },
    )

    assert prepared == 1
    transcript = (out_dir / "1.jsonl").read_text(encoding="utf-8")
    assert "rewritten-0" in transcript
    assert "rewritten-4" in transcript
    assert pending["main/sessions/s1.jsonl"] == {
        "container": "sqlite",
        "generation": "generation-2",
        "lines": 5,
        "last_timestamp": None,
    }


def test_openclaw_legacy_cursor_migration_reoffers_current_generation(tmp_path: pathlib.Path) -> None:
    """The legacy cursor has no generation or prefix identity, so a container
    switch cannot prove the imported prefix survived a rewrite. Replay once."""
    events = [(seq, _openclaw_turn("user", f"turn-{seq}"), 1785308110945 + seq) for seq in range(4)]
    _openclaw_store(tmp_path, "main", {"s1": events}, generations={"s1": "generation-1"})
    source = OpenClawTranscriptSource(tmp_path)

    prepared, out_dir, pending = _prepare_openclaw(
        source,
        tmp_path,
        {"main/sessions/s1.jsonl": {"lines": 3, "last_timestamp": None}},
    )

    assert prepared == 1
    transcript = (out_dir / "1.jsonl").read_text(encoding="utf-8")
    assert "turn-0" in transcript
    assert "turn-3" in transcript
    assert pending["main/sessions/s1.jsonl"]["generation"] == "generation-1"


def test_openclaw_same_generation_without_new_rows_creates_no_job(tmp_path: pathlib.Path) -> None:
    events = [(seq, _openclaw_turn("user", f"turn-{seq}"), 1785308110945 + seq) for seq in range(3)]
    _openclaw_store(tmp_path, "main", {"s1": events}, generations={"s1": "generation-1"})
    source = OpenClawTranscriptSource(tmp_path)

    prepared, out_dir, pending = _prepare_openclaw(
        source,
        tmp_path,
        {
            "main/sessions/s1.jsonl": {
                "container": "sqlite",
                "generation": "generation-1",
                "lines": 3,
                "last_timestamp": None,
            }
        },
    )

    assert prepared == 0
    assert list(out_dir.glob("*.jsonl")) == []
    assert pending["main/sessions/s1.jsonl"] == {
        "container": "sqlite",
        "generation": "generation-1",
        "lines": 3,
        "last_timestamp": None,
    }


def test_openclaw_rewrite_activity_controls_mixed_store_order(tmp_path: pathlib.Path) -> None:
    """Replacement preserves old event timestamps but advances transcript activity,
    which must lift the rewritten session above the early-stop frontier."""
    _openclaw_store(
        tmp_path,
        "main",
        {
            "rewritten": [(0, _openclaw_turn("user", "old-created-at"), 1_000_000_000_000)],
            "ordinary": [(0, _openclaw_turn("user", "ordinary"), 1_700_000_000_000)],
        },
        activity={"rewritten": 1_800_000_000_000, "ordinary": 1_700_000_000_000},
    )

    source = OpenClawTranscriptSource(tmp_path)
    assert [source.key(path) for path in source.discover()] == [
        "main/sessions/rewritten.jsonl",
        "main/sessions/ordinary.jsonl",
    ]


# ── Hermes ─────────────────────────────────────────────────────────────────────


def _hermes_db(tmp_path: pathlib.Path) -> pathlib.Path:
    db = tmp_path / "state.db"
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE sessions (id TEXT PRIMARY KEY);
        CREATE TABLE messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT,
            tool_call_id TEXT,
            tool_calls TEXT,
            tool_name TEXT,
            timestamp REAL NOT NULL
        );
        """
    )
    rows = [
        ("old", "user", "earlier session", None, None, None, 100.0),
        ("new", "system", "you are hermes", None, None, None, 200.0),
        ("new", "user", "delete the temp files", None, None, None, 201.0),
        ("new", "assistant", None, None, '[{"name":"shell"}]', None, 202.0),
        ("new", "tool", "removed 3 files", "call_1", None, "shell", 203.0),
        ("new", "assistant", "Done — removed 3 files.", None, None, None, 204.0),
    ]
    conn.executemany(
        "INSERT INTO messages (session_id, role, content, tool_call_id, tool_calls, tool_name, timestamp)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        rows,
    )
    conn.commit()
    conn.close()
    return db


def test_hermes_default_db_follows_hermes_home(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    home = tmp_path / "Hermes Home %41 #片段"
    monkeypatch.setenv("HERMES_HOME", str(home))

    assert state_db_path() == home / "state.db"
    assert HermesTranscriptSource().root() == home


def test_hermes_native_windows_default_uses_local_appdata(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    monkeypatch.delenv("HERMES_HOME", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr("memu.hosts.hermes.sessions.sys.platform", "win32")

    assert state_db_path() == tmp_path / "hermes" / "state.db"


@pytest.mark.parametrize("platform", ["win32", "linux"])
def test_hermes_home_falls_back_to_platform_default(monkeypatch, tmp_path, platform):
    from memu.hosts.hermes.sessions import hermes_home

    monkeypatch.delenv("HERMES_HOME", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setattr("memu.hosts.hermes.sessions.sys.platform", platform)
    monkeypatch.setattr(pathlib.Path, "home", lambda: tmp_path)
    expected = tmp_path / "AppData/Local/hermes" if platform == "win32" else tmp_path / ".hermes"
    assert hermes_home() == expected
    assert state_db_path() == expected / "state.db"


@pytest.mark.parametrize("user_position", ["none", "before", "after"])
def test_hermes_excludes_async_context_and_preserves_merged_user_text(tmp_path, user_position):
    source = HermesTranscriptSource(tmp_path / "state.db")
    token = "a" * 32
    delivery = f"<!-- memu-hermes-retrieval:{token} -->\nold memory\n<!-- /memu-hermes-retrieval:{token} -->"
    parts = {"none": [delivery], "before": ["new user input", delivery], "after": [delivery, "new user input"]}
    row = {"role": "user", "content": "\n\n".join(parts[user_position]), "timestamp": 123, "future_field": "keep"}
    record = json.dumps(row)
    if user_position == "none":
        assert source.classify(record) == RecordKind.OTHER
    else:
        assert source.classify(record) == RecordKind.MESSAGE
        assert json.loads(source.sanitize(tmp_path / "session", record)) == {**row, "content": "new user input"}
    assistant = json.dumps({**row, "role": "assistant"})
    assert source.classify(assistant) == RecordKind.MESSAGE
    assert source.sanitize(tmp_path / "session", assistant) == assistant


def test_hermes_discovers_sessions_most_recent_first(tmp_path: pathlib.Path) -> None:
    source = HermesTranscriptSource(_hermes_db(tmp_path))
    assert source.exists()
    assert [source.key(path) for path in source.discover()] == ["new", "old"]


def test_hermes_reads_and_classifies_rows(tmp_path: pathlib.Path) -> None:
    source = HermesTranscriptSource(_hermes_db(tmp_path))
    (session,) = [path for path in source.discover() if source.key(path) == "new"]

    records = source.read_records(session)
    kinds = [source.classify(record) for record in records]
    assert kinds == [
        RecordKind.OTHER,  # system prompt
        RecordKind.MESSAGE,  # user turn
        RecordKind.TOOL,  # assistant tool_calls, no prose
        RecordKind.TOOL,  # tool output
        RecordKind.MESSAGE,  # assistant answer
    ]
    assert source.timestamp(records[1]) == "1970-01-01T00:03:21+00:00"


def test_hermes_missing_db_is_empty_not_an_error(tmp_path: pathlib.Path) -> None:
    source = HermesTranscriptSource(tmp_path / "state.db")
    assert not source.exists()
    assert source.discover() == []


def test_hermes_opens_paths_with_uri_special_characters(tmp_path: pathlib.Path) -> None:
    """Pasted raw into a file: URI, '%' would percent-decode and '#' would
    truncate the path — silently taking ?mode=ro with it. So the URI is escaped."""
    import pytest

    weird = tmp_path / "pct %41 #frag"
    weird.mkdir()
    source = HermesTranscriptSource(_hermes_db(weird))

    assert [source.key(path) for path in source.discover()] == ["new", "old"]
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        source._connect().execute("INSERT INTO messages (session_id, role, timestamp) VALUES ('x', 'user', 1)")


# ── WorkBuddy ────────────────────────────────────────────────────────────────


def test_workbuddy_classify_conversation_turns() -> None:
    source = WorkBuddyTranscriptSource()
    user = {
        "type": "message",
        "role": "user",
        "content": [{"type": "input_text", "text": "fix the bug"}],
    }
    assistant = {
        "type": "message",
        "role": "assistant",
        "content": [{"type": "output_text", "text": "On it."}],
    }
    assert source.classify(_line(user)) is RecordKind.MESSAGE
    assert source.classify(_line(assistant)) is RecordKind.MESSAGE


def test_workbuddy_classify_tool_records() -> None:
    """WorkBuddy logs tool calls and results as standalone records — the same
    pattern Codex uses, unlike Claude Code / Cursor which nest them in message
    content blocks."""
    source = WorkBuddyTranscriptSource()
    function_call = {
        "type": "function_call",
        "name": "Bash",
        "callId": "chatcmpl-tool-abc123",
        "arguments": '{"command": "ls"}',
    }
    function_call_result = {
        "type": "function_call_result",
        "name": "Bash",
        "callId": "chatcmpl-tool-abc123",
        "status": "completed",
        "output": {"type": "text", "text": "file1.txt\nfile2.txt"},
    }
    assert source.classify(_line(function_call)) is RecordKind.TOOL
    assert source.classify(_line(function_call_result)) is RecordKind.TOOL


def test_workbuddy_drops_noise() -> None:
    source = WorkBuddyTranscriptSource()
    reasoning = {
        "type": "reasoning",
        "rawContent": [{"type": "reasoning_text", "text": "thinking..."}],
    }
    snapshot = {"type": "file-history-snapshot", "snapshot": {}}
    title = {"type": "ai-title", "aiTitle": "test session"}
    assert source.classify(_line(reasoning)) is RecordKind.OTHER
    assert source.classify(_line(snapshot)) is RecordKind.OTHER
    assert source.classify(_line(title)) is RecordKind.OTHER
    assert source.classify("not json") is RecordKind.OTHER


def test_workbuddy_timestamp_accepts_epoch_millis() -> None:
    source = WorkBuddyTranscriptSource()
    millis = {"type": "message", "role": "user", "timestamp": 1784435392565}
    iso = {"type": "message", "role": "user", "timestamp": "2026-07-19T04:29:52.565000+00:00"}
    assert source.timestamp(_line(millis)) == "2026-07-19T04:29:52.565000+00:00"
    assert source.timestamp(_line(iso)) == "2026-07-19T04:29:52.565000+00:00"
    assert source.timestamp(_line({"type": "reasoning"})) is None


def test_workbuddy_discover(tmp_path: pathlib.Path) -> None:
    """WorkBuddy keeps one directory per escaped cwd, one JSONL per session."""
    project = tmp_path / "d-Users-proj"
    project.mkdir()
    session = project / "abc-123.jsonl"
    session.write_text(
        '{"type":"message","role":"user","content":[{"type":"input_text","text":"hi"}]}\n',
        encoding="utf-8",
    )
    stray = tmp_path / "app" / "sessions.json"
    stray.parent.mkdir()
    stray.write_text("{}\n", encoding="utf-8")

    source = WorkBuddyTranscriptSource(tmp_path)
    assert source.exists()
    assert source.discover() == [session]
    assert source.key(session) == "d-Users-proj/abc-123.jsonl"
