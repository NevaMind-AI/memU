"""Track-aware transcript dehydration across host adapters."""

from __future__ import annotations

import json
import pathlib
import sqlite3
from typing import Any

from memu.hosts.bridging.dehydrate import (
    TOOL_OUTPUT_LIMIT,
    compact_tool_arguments_string,
    project_message_envelope,
    strip_transport_noise,
    truncate_head_tail,
)
from memu.hosts.bridging.transcripts import prepare_transcripts
from memu.hosts.claude_code.desktop_sessions import ClaudeDesktopTranscriptSource
from memu.hosts.claude_code.sessions import ClaudeCodeTranscriptSource
from memu.hosts.codex.sessions import CodexTranscriptSource
from memu.hosts.cowork.sessions import CoworkTranscriptSource
from memu.hosts.cursor.sessions import CursorTranscriptSource
from memu.hosts.hermes.sessions import HermesTranscriptSource
from memu.hosts.openclaw.sessions import OpenClawTranscriptSource
from memu.hosts.pi.sessions import PiTranscriptSource
from memu.hosts.workbuddy.sessions import WorkBuddyTranscriptSource


def _line(entry: dict[str, Any]) -> str:
    return json.dumps(entry, ensure_ascii=False)


def test_pi_prepare_separates_memory_from_skill_and_strips_images_and_thinking(tmp_path: pathlib.Path) -> None:
    root = tmp_path / "sessions"
    session = root / "--proj--" / "2026-10-13T01-00-00-000Z_s1.jsonl"
    session.parent.mkdir(parents=True)

    huge_b64 = "A" * 50_000
    huge_output = "HEAD-" + ("x" * 10_000) + "-TAIL"
    huge_file = "line1\n" + ("code\n" * 500)
    records = [
        {
            "type": "message",
            "id": "u1",
            "message": {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Fix the bug shown in this screenshot."},
                    {"type": "image", "data": huge_b64, "mimeType": "image/png"},
                ],
            },
        },
        {
            "type": "message",
            "id": "a1",
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "Long internal CoT reasoning " * 100, "thinkingSignature": "sig"},
                    {"type": "text", "text": "Updating the file and checking tests."},
                    {
                        "type": "toolCall",
                        "id": "c1",
                        "name": "write",
                        "arguments": {"path": "app.py", "content": huge_file},
                    },
                ],
            },
        },
        {
            "type": "message",
            "id": "t1",
            "message": {
                "role": "toolResult",
                "toolCallId": "c1",
                "toolName": "bash",
                "isError": False,
                "content": [
                    {"type": "text", "text": huge_output},
                    {"type": "image", "data": huge_b64, "mimeType": "image/png"},
                ],
            },
        },
        {
            "type": "message",
            "id": "b1",
            "message": {
                "role": "bashExecution",
                "command": "pytest",
                "output": huge_output,
            },
        },
    ]
    session.write_text("\n".join(_line(r) for r in records) + "\n", encoding="utf-8")

    out = tmp_path / "out"
    assert prepare_transcripts(PiTranscriptSource(root), out, tmp_path / "m.json", 10, tmp_path / "p.json") == 1

    memory_text = (out / "1.jsonl").read_text(encoding="utf-8")
    full_text = (out / "1_full.jsonl").read_text(encoding="utf-8")

    assert huge_b64 not in memory_text
    assert huge_b64 not in full_text
    assert "Long internal CoT" not in memory_text
    assert "Long internal CoT" not in full_text
    assert "toolCall" not in memory_text

    mem_rows = [json.loads(line) for line in memory_text.splitlines()]
    assert [r["message"]["content"] for r in mem_rows] == [
        [{"type": "text", "text": "Fix the bug shown in this screenshot."}],
        [{"type": "text", "text": "Updating the file and checking tests."}],
    ]

    full_rows = [json.loads(line) for line in full_text.splitlines()]
    assert len(full_rows) == 4
    # Binary images became small placeholders on the skill track
    assert full_rows[0]["message"]["content"][1] == {
        "type": "image",
        "omitted": "binary media omitted",
        "mimeType": "image/png",
    }
    # Oversized write content was truncated while keeping the path intact
    write_args = full_rows[1]["message"]["content"][1]["arguments"]
    assert write_args["path"] == "app.py"
    assert "[truncated " in write_args["content"]
    # Oversized toolResult kept head + tail and truncated marker
    tr_text = full_rows[2]["message"]["content"][0]["text"]
    assert tr_text.startswith("HEAD-") and tr_text.endswith("-TAIL")
    assert "[truncated " in tr_text
    assert len(tr_text) < TOOL_OUTPUT_LIMIT + 100
    # bashExecution also bounded
    bash_out = full_rows[3]["message"]["output"]
    assert bash_out.startswith("HEAD-") and bash_out.endswith("-TAIL")


def _claude_question(tool_id: str = "ask1") -> dict[str, Any]:
    questions = [{"question": "周报语言?"}, {"question": "Which days?"}]
    call = {"type": "tool_use", "name": "AskUserQuestion", "id": tool_id, "input": {"questions": questions}}
    return {"type": "assistant", "message": {"role": "assistant", "content": [call]}}


def _claude_answer(tool_id: str = "ask1") -> dict[str, Any]:
    result = {"type": "tool_result", "tool_use_id": tool_id, "content": "Tool output for skills only"}
    return {
        "type": "user",
        "message": {"role": "user", "content": [result]},
        "toolUseResult": {
            "questions": _claude_question()["message"]["content"][0]["input"]["questions"],
            "answers": {"Which days?": "Mon, Fri", "周报语言?": "英语", "Unasked": "ignore me"},
        },
    }


def test_claude_question_answers_survive_a_cursor_between_question_and_result(tmp_path: pathlib.Path) -> None:
    root = tmp_path / "logs"
    root.mkdir()
    session = root / "chat.jsonl"
    source = ClaudeDesktopTranscriptSource(root, cowork_roots=[])
    out, manifest, pending = tmp_path / "out", tmp_path / "manifest", tmp_path / "pending"
    session.write_text(_line(_claude_question()) + "\n", encoding="utf-8")
    assert prepare_transcripts(source, out, manifest, 10, pending) == 1
    pending.replace(manifest)

    result = _claude_answer()
    with session.open("a", encoding="utf-8") as stream:
        stream.write(_line(result) + "\n")
    assert prepare_transcripts(source, out, manifest, 10, pending) == 1
    memory = json.loads((out / "1.jsonl").read_text(encoding="utf-8"))
    assert memory["message"] == {
        "role": "user",
        "content": [
            {
                "type": "text",
                "text": "Question: 周报语言?\nUser answer: 英语\nQuestion: Which days?\nUser answer: Mon, Fri",
            }
        ],
    }
    assert "toolUseResult" not in memory
    assert json.loads((out / "1_full.jsonl").read_text(encoding="utf-8")) == {
        "type": "user",
        "message": result["message"],
    }
    assert json.loads(pending.read_text(encoding="utf-8"))["chat.jsonl"]["lines"] == 2
    pending.replace(manifest)
    assert prepare_transcripts(source, out, manifest, 10, pending) == 0


def test_claude_only_accepts_matching_successful_answers_and_keeps_typed_text(tmp_path: pathlib.Path) -> None:
    other = _claude_question("other")
    other["message"]["content"][0]["name"] = "OtherTool"
    error = _claude_answer("error")
    error["message"]["content"][0]["is_error"] = True
    invalid = _claude_answer("invalid")
    invalid["toolUseResult"]["answers"] = {"周报语言?": "  ", "Which days?": ["Mon"]}
    mixed = _claude_answer()
    mixed["message"]["content"].append({"type": "text", "text": "Only for this project."})
    records = [
        other,
        _claude_answer("other"),
        _claude_question("error"),
        error,
        _claude_question("summary"),
        {**_claude_answer("summary"), "isCompactSummary": True},
        _claude_question("meta"),
        {**_claude_answer("meta"), "isMeta": True},
        _claude_question("invalid"),
        invalid,
        _claude_question(),
        _claude_answer("unrelated"),
        mixed,
        _claude_answer(),
    ]
    (tmp_path / "chat.jsonl").write_text("".join(_line(row) + "\n" for row in records), encoding="utf-8")
    out = tmp_path / "out"
    assert prepare_transcripts(ClaudeCodeTranscriptSource(tmp_path), out, tmp_path / "m", 10, tmp_path / "p") == 1
    blocks = json.loads((out / "1.jsonl").read_text(encoding="utf-8"))["message"]["content"]
    assert [block["text"] for block in blocks] == [
        "Question: 周报语言?\nUser answer: 英语\nQuestion: Which days?\nUser answer: Mon, Fri",
        "Only for this project.",
    ]


def test_claude_code_prepare_dehydrates_mixed_blocks_and_transport_wrappers(tmp_path: pathlib.Path) -> None:
    session = tmp_path / "sess.jsonl"
    huge_b64 = "B" * 20_000
    huge_res = "START-" + ("y" * 5_000) + "-END"
    records = [
        {
            "type": "user",
            "message": {
                "role": "user",
                "content": "<task-notification><status>ok</status></task-notification>",
            },
        },
        {
            "type": "user",
            "message": {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Remember: use ruff. <system-reminder>ignore me</system-reminder>"},
                    {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": huge_b64}},
                ],
            },
        },
        {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "secret thought"},
                    {"type": "text", "text": "Noted."},
                    {"type": "tool_use", "name": "Write", "input": {"file_path": "a.txt", "content": "z" * 3000}},
                ],
            },
        },
        {
            "type": "user",
            "message": {
                "role": "user",
                "content": [{"type": "tool_result", "content": huge_res}],
            },
        },
    ]
    session.write_text("\n".join(_line(r) for r in records) + "\n", encoding="utf-8")

    out = tmp_path / "out"
    assert (
        prepare_transcripts(ClaudeCodeTranscriptSource(tmp_path), out, tmp_path / "m.json", 10, tmp_path / "p.json")
        == 1
    )

    memory_rows = [json.loads(line) for line in (out / "1.jsonl").read_text(encoding="utf-8").splitlines()]
    full_rows = [json.loads(line) for line in (out / "1_full.jsonl").read_text(encoding="utf-8").splitlines()]

    # Transport-only wrapper message produced None and was dropped cleanly
    assert len(memory_rows) == 2
    assert memory_rows[0]["message"]["content"] == [{"type": "text", "text": "Remember: use ruff."}]
    assert memory_rows[1]["message"]["content"] == [{"type": "text", "text": "Noted."}]

    full_text = (out / "1_full.jsonl").read_text(encoding="utf-8")
    assert huge_b64 not in full_text
    assert "secret thought" not in full_text
    assert "ignore me" not in full_text
    assert full_rows[1]["message"]["content"][1]["input"]["file_path"] == "a.txt"
    assert "[truncated " in full_rows[1]["message"]["content"][1]["input"]["content"]
    tr = full_rows[2]["message"]["content"][0]["content"]
    assert tr.startswith("START-") and tr.endswith("-END") and "[truncated " in tr


def test_codex_and_workbuddy_dehydrate_images_and_large_tool_payloads(tmp_path: pathlib.Path) -> None:
    codex_dir = tmp_path / "codex"
    codex_dir.mkdir()
    huge_b64_url = "data:image/png;base64," + ("C" * 5000)
    codex_records = [
        {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "user",
                "content": [
                    {"type": "input_text", "text": "<hook_prompt>noisy</hook_prompt>\nReal question"},
                    {"type": "input_image", "image_url": huge_b64_url},
                ],
            },
        },
        {
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "write_file",
                "arguments": json.dumps({"path": "big.py", "content": "W" * 3000}),
                "call_id": "c1",
            },
        },
        {
            "type": "response_item",
            "payload": {
                "type": "function_call_output",
                "call_id": "c1",
                "output": "OUT1-" + ("Q" * 4000) + "-OUT2",
            },
        },
    ]
    (codex_dir / "rollout-s1.jsonl").write_text("\n".join(_line(r) for r in codex_records) + "\n", encoding="utf-8")
    out_c = tmp_path / "out_codex"
    assert (
        prepare_transcripts(CodexTranscriptSource(codex_dir), out_c, tmp_path / "mc.json", 10, tmp_path / "pc.json")
        == 1
    )
    assert huge_b64_url not in (out_c / "1.jsonl").read_text(encoding="utf-8")
    assert "noisy" not in (out_c / "1.jsonl").read_text(encoding="utf-8")
    full_c = [json.loads(line) for line in (out_c / "1_full.jsonl").read_text(encoding="utf-8").splitlines()]
    assert full_c[0]["payload"]["content"][1]["omitted"] == "binary media omitted"
    assert "[truncated " in full_c[1]["payload"]["arguments"]
    assert full_c[2]["payload"]["output"].startswith("OUT1-") and full_c[2]["payload"]["output"].endswith("-OUT2")

    wb_dir = tmp_path / "wb" / "proj"
    wb_dir.mkdir(parents=True)
    wb_records: list[dict[str, Any]] = [
        {
            "type": "message",
            "role": "user",
            "id": "u1",
            "sessionId": "s1",
            "cwd": "/repo",
            "__codebuddyLocal": {"sensitiveUserInputReviewed": True},
            "_meta": {"baggage": "workbuddy.client_platform=pc"},
            "providerData": {"conversationRequestId": "req1"},
            "message": {"usage": {"input_tokens": 50}},
            "content": [{"type": "input_text", "text": "Deploy carefully", "providerData": {"annotations": []}}],
        },
        {
            "type": "function_call_result",
            "name": "Bash",
            "message": {"usage": {"input_tokens": 100}},
            "providerData": {"toolResult": {"content": "UNBOUNDED-" + ("Z" * 5000)}},
            "output": {"type": "text", "text": "BEG-" + ("Z" * 5000) + "-END"},
        },
    ]
    (wb_dir / "s1.jsonl").write_text("\n".join(_line(r) for r in wb_records) + "\n", encoding="utf-8")
    out_w = tmp_path / "out_wb"
    assert (
        prepare_transcripts(
            WorkBuddyTranscriptSource(tmp_path / "wb"), out_w, tmp_path / "mw.json", 10, tmp_path / "pw.json"
        )
        == 1
    )
    mem_wb = (out_w / "1.jsonl").read_text(encoding="utf-8")
    assert "providerData" not in mem_wb and "_meta" not in mem_wb and "__codebuddyLocal" not in mem_wb
    full_w = [json.loads(line) for line in (out_w / "1_full.jsonl").read_text(encoding="utf-8").splitlines()]
    assert "providerData" not in full_w[1] and "message" not in full_w[1]
    assert full_w[1]["output"]["text"].startswith("BEG-") and "[truncated " in full_w[1]["output"]["text"]


def test_hermes_and_cursor_and_openclaw_track_projection(tmp_path: pathlib.Path) -> None:
    db = tmp_path / "state.db"
    with sqlite3.connect(db) as conn:
        conn.executescript(
            "CREATE TABLE sessions (id TEXT PRIMARY KEY); "
            "CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, role TEXT NOT NULL, content TEXT, tool_call_id TEXT, tool_calls TEXT, tool_name TEXT, timestamp REAL NOT NULL);"
        )
        conn.execute(
            "INSERT INTO messages(session_id,role,content,tool_calls,timestamp) VALUES (?,?,?,?,?)",
            ("s1", "assistant", "Done fixing tests.", json.dumps([{"name": "shell", "arg": "x" * 2000}]), 1.0),
        )
        conn.execute(
            "INSERT INTO messages(session_id,role,content,tool_call_id,tool_name,timestamp) VALUES (?,?,?,?,?,?)",
            ("s1", "tool", "TOP-" + ("L" * 4000) + "-BOT", "c1", "shell", 2.0),
        )
    out_h = tmp_path / "out_hermes"
    assert prepare_transcripts(HermesTranscriptSource(db), out_h, tmp_path / "mh.json", 10, tmp_path / "ph.json") == 1
    mem_h = [json.loads(line) for line in (out_h / "1.jsonl").read_text(encoding="utf-8").splitlines()]
    full_h = [json.loads(line) for line in (out_h / "1_full.jsonl").read_text(encoding="utf-8").splitlines()]
    assert "tool_calls" not in mem_h[0]
    assert "[truncated " in full_h[0]["tool_calls"]
    assert full_h[1]["content"].startswith("TOP-") and full_h[1]["content"].endswith("-BOT")

    cursor_dir = tmp_path / "cursor" / "p" / "agent-transcripts" / "s1"
    cursor_dir.mkdir(parents=True)
    (cursor_dir / "s1.jsonl").write_text(
        _line({
            "role": "assistant",
            "message": {
                "content": [
                    {"type": "thinking", "thinking": "hidden"},
                    {"type": "text", "text": "Running cmd"},
                    {"type": "tool_use", "name": "Shell", "input": {"command": "echo ok"}},
                ]
            },
        })
        + "\n",
        encoding="utf-8",
    )
    out_cur = tmp_path / "out_cursor"
    assert (
        prepare_transcripts(
            CursorTranscriptSource(tmp_path / "cursor"), out_cur, tmp_path / "mcur.json", 10, tmp_path / "pcur.json"
        )
        == 1
    )
    assert json.loads((out_cur / "1.jsonl").read_text(encoding="utf-8"))["message"]["content"] == [
        {"type": "text", "text": "Running cmd"}
    ]
    assert "hidden" not in (out_cur / "1_full.jsonl").read_text(encoding="utf-8")

    # OpenClaw shares Pi's message format
    oc_dir = tmp_path / "oc" / "main" / "sessions"
    oc_dir.mkdir(parents=True)
    (oc_dir / "s1.jsonl").write_text(
        _line({
            "type": "message",
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "hidden"},
                    {"type": "text", "text": "Checked"},
                    {"type": "toolCall", "name": "exec", "arguments": {"command": "ls"}},
                ],
            },
        })
        + "\n",
        encoding="utf-8",
    )
    out_oc = tmp_path / "out_oc"
    assert (
        prepare_transcripts(
            OpenClawTranscriptSource(tmp_path / "oc"), out_oc, tmp_path / "moc.json", 10, tmp_path / "poc.json"
        )
        == 1
    )
    assert json.loads((out_oc / "1.jsonl").read_text(encoding="utf-8"))["message"]["content"] == [
        {"type": "text", "text": "Checked"}
    ]


def test_dehydrate_edge_cases() -> None:
    assert strip_transport_noise("  <system-reminder>x</system-reminder>\nHello  ") == "Hello"
    assert (
        strip_transport_noise(
            "<system_reminder>ignore</system_reminder><attached_files>a.py</attached_files><user_query>Fix lint</user_query>"
        )
        == "Fix lint"
    )
    assert truncate_head_tail("   ", limit=10, head=5, tail=0) == ("   ", False)
    head_only, did_trim = truncate_head_tail("abcdefghij" * 5, limit=15, head=10, tail=0)
    assert did_trim is True
    assert head_only.startswith("abcdefghij") and "[truncated " in head_only

    # Malformed tool arguments & malformed envelope lines are returned safely without crashing
    assert compact_tool_arguments_string("{not-json" * 50) != ""
    assert project_message_envelope("{bad json", "skill") == "{bad json"

    # Short non-binary image URLs (<128 chars) are preserved on the skill track
    short_img_line = _line({
        "type": "message",
        "message": {
            "role": "user",
            "content": [{"type": "input_image", "image_url": "https://example.com/a.png"}],
        },
    })
    assert "https://example.com/a.png" in (project_message_envelope(short_img_line, "skill") or "")
    assert project_message_envelope(short_img_line, "memory") is None


def test_compact_tool_arguments_string_preserves_anchor_fields_and_skips_wrapper_only_sessions(
    tmp_path: pathlib.Path,
) -> None:
    raw_edit = json.dumps({
        "old_string": "A" * 800,
        "file_path": "src/memu/database/sqlite/db.py",
        "new_string": "B" * 800,
    })
    compacted, changed = compact_tool_arguments_string(raw_edit)
    assert changed is True
    assert len(compacted) <= 1000
    parsed = json.loads(compacted)
    assert parsed["file_path"] == "src/memu/database/sqlite/db.py"
    assert "[truncated " in parsed["old_string"] and "[truncated " in parsed["new_string"]

    # Many bulky extra keys still fall back to anchor-preserving JSON rather than mid-string slicing
    many_fields = {f"blob_{i}": "Z" * 120 for i in range(15)}
    many_fields["file_path"] = "src/keep_me.py"
    many_comp, did_compact = compact_tool_arguments_string(json.dumps(many_fields))
    assert did_compact is True and len(many_comp) <= 1000
    assert json.loads(many_comp)["file_path"] == "src/keep_me.py"

    # Wrapper-only sessions produce empty tracks on both sides -> recorded in pending cursor, zero jobs emitted
    claude_dir = tmp_path / "claude"
    claude_dir.mkdir()
    (claude_dir / "noise.jsonl").write_text(
        _line({
            "type": "user",
            "timestamp": "2026-10-01T00:00:00Z",
            "message": {"role": "user", "content": "<task-notification><status>ok</status></task-notification>"},
        })
        + "\n",
        encoding="utf-8",
    )
    out = tmp_path / "out"
    pending = tmp_path / "pending.json"
    assert prepare_transcripts(ClaudeCodeTranscriptSource(claude_dir), out, tmp_path / "m.json", 1, pending) == 0
    assert list(out.glob("*.jsonl")) == []
    assert "noise.jsonl" in json.loads(pending.read_text(encoding="utf-8"))


def test_claude_desktop_and_cowork_and_cursor_composer_project_tracks(tmp_path: pathlib.Path) -> None:
    code_dir = tmp_path / "code"
    code_dir.mkdir()
    huge_b64 = "D" * 10_000
    (code_dir / "s1.jsonl").write_text(
        "\n".join([
            _line({
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "content": [
                        {"type": "thinking", "thinking": "hidden cot"},
                        {"type": "text", "text": "Deploying service."},
                        {"type": "tool_use", "name": "Write", "input": {"file_path": "f.py", "content": "x" * 2000}},
                    ],
                },
            }),
            _line({
                "type": "user",
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "content": [
                                {
                                    "type": "image",
                                    "source": {"type": "base64", "media_type": "image/png", "data": huge_b64},
                                }
                            ],
                        }
                    ],
                },
            }),
        ])
        + "\n",
        encoding="utf-8",
    )
    cowork_root = tmp_path / "cowork"
    audit = cowork_root / "local-agent-mode-sessions" / "acc" / "org" / "local_cw1" / "audit.jsonl"
    audit.parent.mkdir(parents=True)
    audit.write_text(
        _line({
            "type": "assistant",
            "timestamp": "2026-10-01T00:00:00Z",
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "cowork cot"},
                    {"type": "text", "text": "Cowork reply."},
                    {"type": "tool_use", "name": "Bash", "input": {"command": "ls", "extra": "y" * 2000}},
                ],
            },
        })
        + "\n",
        encoding="utf-8",
    )

    # Standalone Cowork source strips thinking & inline tool_use on memory track
    out_cw = tmp_path / "out_cw"
    assert (
        prepare_transcripts(
            CoworkTranscriptSource([cowork_root]), out_cw, tmp_path / "mcw.json", 10, tmp_path / "pcw.json"
        )
        == 1
    )
    assert json.loads((out_cw / "1.jsonl").read_text(encoding="utf-8"))["message"]["content"] == [
        {"type": "text", "text": "Cowork reply."}
    ]
    cw_skill_text = (out_cw / "1_full.jsonl").read_text(encoding="utf-8")
    assert "cowork cot" not in cw_skill_text and "[truncated " in cw_skill_text

    # Composite ClaudeDesktopTranscriptSource (CLI entrypoint) forwards project_track cleanly
    out_cd = tmp_path / "out_cd"
    assert (
        prepare_transcripts(
            ClaudeDesktopTranscriptSource(code_dir, [cowork_root]),
            out_cd,
            tmp_path / "mcd.json",
            10,
            tmp_path / "pcd.json",
        )
        == 2
    )
    combined_mem = (out_cd / "1.jsonl").read_text(encoding="utf-8") + (out_cd / "2.jsonl").read_text(encoding="utf-8")
    combined_skill = (out_cd / "1_full.jsonl").read_text(encoding="utf-8") + (out_cd / "2_full.jsonl").read_text(
        encoding="utf-8"
    )
    assert "hidden cot" not in combined_mem and "cowork cot" not in combined_mem
    assert "tool_use" not in combined_mem
    assert huge_b64 not in combined_skill and "[truncated " in combined_skill

    # Cursor IDE Composer SQLite container
    vscdb = tmp_path / "state.vscdb"
    with sqlite3.connect(vscdb) as conn:
        conn.execute("CREATE TABLE cursorDiskKV (key TEXT PRIMARY KEY, value TEXT)")
        composer_payload = {
            "composerId": "comp-1",
            "lastUpdatedAt": 1760000000000,
            "fullConversationHeadersOnly": [{"bubbleId": "b1"}, {"bubbleId": "b2"}],
        }
        conn.execute("INSERT INTO cursorDiskKV VALUES (?, ?)", ("composerData:comp-1", json.dumps(composer_payload)))
        conn.execute(
            "INSERT INTO cursorDiskKV VALUES (?, ?)",
            (
                "bubbleId:comp-1:b1",
                json.dumps({"type": 1, "text": "<system-reminder>noise</system-reminder>\nKeep this"}),
            ),
        )
        conn.execute(
            "INSERT INTO cursorDiskKV VALUES (?, ?)",
            (
                "bubbleId:comp-1:b2",
                json.dumps({
                    "type": 2,
                    "text": "Editing",
                    "toolFormerData": {"name": "Write", "params": {"content": "z" * 2000}},
                }),
            ),
        )
    out_comp = tmp_path / "out_comp"
    assert (
        prepare_transcripts(
            CursorTranscriptSource(vscdb), out_comp, tmp_path / "mcomp.json", 10, tmp_path / "pcomp.json"
        )
        == 1
    )
    comp_mem = [json.loads(line) for line in (out_comp / "1.jsonl").read_text(encoding="utf-8").splitlines()]
    assert comp_mem[0]["message"]["content"] == [{"type": "text", "text": "Keep this"}]
    assert comp_mem[1]["message"]["content"] == [{"type": "text", "text": "Editing"}]
    assert "[truncated " in (out_comp / "1_full.jsonl").read_text(encoding="utf-8")
