"""The native Cursor store preserves submission identity across rewrites and late replies."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Sequence
from pathlib import Path

import pytest

from memu.hosts.bridging.transcripts import prepare_transcripts, promote_session_changes
from memu.hosts.cursor import submissions
from memu.hosts.cursor.sessions import CursorTranscriptSource
from memu.hosts.cursor.submissions import completed_receipt, finish_prompt, record_response, wait_for_transcript
from memu.hosts.cursor.turns import prompt_digest


def _number(value: int) -> bytes:
    result = bytearray()
    while value >= 128:
        result.append((value & 127) | 128)
        value >>= 7
    result.append(value)
    return bytes(result)


def _field(key: int, value: bytes) -> bytes:
    return _number(key * 8 + 2) + _number(len(value)) + value


class NativeSession:
    def __init__(self, root: Path) -> None:
        self.base = root
        self.store = root / "daemon" / "sessions" / "chat" / "session.sqlite"
        self.store.parent.mkdir(parents=True)
        with sqlite3.connect(self.store) as db:
            db.execute("CREATE TABLE cursorDiskKV (key TEXT PRIMARY KEY, value BLOB)")
            db.execute("CREATE TABLE ItemTable (key TEXT PRIMARY KEY, value TEXT)")
        self.export = root / "logs/project/agent-transcripts/chat/chat.jsonl"
        self.export.parent.mkdir(parents=True)
        self.out = root / "out"
        self.manifest = root / "manifest"
        self.pending = root / "pending"
        self.source = CursorTranscriptSource(root / "logs", daemon_root=root / "daemon", submissions_base=root)

    def complete(self, generation: str, text: str | None = None) -> None:
        event = {"conversation_id": "chat", "generation_id": generation}
        if text is not None:
            record_response(self.base, {**event, "text": text})
        finish_prompt(self.base, {**event, "status": "completed"})

    @staticmethod
    def _put(db: sqlite3.Connection, value: bytes) -> bytes:
        digest = hashlib.sha256(value)
        db.execute("INSERT OR REPLACE INTO cursorDiskKV VALUES (?,?)", (f"agentKv:blob:{digest.hexdigest()}", value))
        return digest.digest()

    def write(
        self,
        turns: Sequence[tuple[str, int | None, str, str | list[dict[str, object]] | None]],
        *,
        compacted_rows: int = 0,
    ) -> None:
        with sqlite3.connect(self.store) as db:
            body: list[dict[str, object]] = []
            refs = []
            for generation, submitted, prompt, answer in turns:
                user = _field(1, prompt.encode())
                if submitted is not None:
                    user += _number(25 * 8) + _number(submitted)
                steps = (
                    _field(2, self._put(db, _field(1, _field(1, answer.encode())))) if isinstance(answer, str) else b""
                )
                refs.append(
                    self._put(db, _field(1, _field(1, self._put(db, user)) + steps + _field(3, generation.encode())))
                )
                body.append({
                    "role": "user",
                    "content": [],
                    "providerOptions": {"cursor": {"requestId": generation}},
                })
                if isinstance(answer, str):
                    body.append({
                        "role": "assistant",
                        "content": [{"type": "text", "text": answer}],
                        "providerOptions": {"cursor": {"modelProviderMessageId": generation}},
                    })
                elif isinstance(answer, list):
                    body.extend(answer)
            for index, message in enumerate(body):
                ref = self._put(db, json.dumps(message).encode())
                db.execute("INSERT OR REPLACE INTO cursorDiskKV VALUES (?,?)", (f"agentHost:prompt:{index:012d}", ref))
            for index, ref in enumerate(refs[:-1]):
                db.execute("INSERT OR REPLACE INTO cursorDiskKV VALUES (?,?)", (f"agentHost:turns:{index:012d}", ref))
            header = json.dumps({
                "version": 1,
                "body": [compacted_rows, len(body)],
                "turns": [0, max(0, len(refs) - 1)],
                "lastTurn": refs[-1].hex() if refs else None,
            }).encode()
            root = self._put(db, len(header).to_bytes(4, "little") + header).hex()
            manifest = {"manifestVersion": 2, "sessionId": "chat", "latestRootBlobIdHex": root}
            db.execute(
                "INSERT OR REPLACE INTO ItemTable VALUES ('agentHost:sessionManifest', ?)", (json.dumps(manifest),)
            )

    def prepare(self, jobs: int = 1) -> list[str]:
        count = prepare_transcripts(self.source, self.out, self.manifest, jobs, self.pending)
        if not count:
            return []
        return [
            block["message"]["content"]
            for block in map(json.loads, (self.out / "1.jsonl").read_text().splitlines())
            if block["role"] == "user"
        ]

    def commit(self) -> None:
        self.pending.replace(self.manifest)


def test_native_cursor_resumes_after_only_the_first_batch_commits(tmp_path: Path) -> None:
    session = NativeSession(tmp_path)
    session.write([("one", 1796981240000, "First", "OK"), ("two", 1796981240001, "Second", "OK")])
    session.complete("one")
    session.complete("two")
    assert (
        prepare_transcripts(
            session.source,
            session.out,
            session.manifest,
            2,
            session.pending,
            memory_budget_bytes=200,
            stage_changes_only=True,
        )
        == 2
    )
    windows = json.loads((session.out / ".windows.json").read_text())
    promote_session_changes(session.manifest, session.pending, segments=windows["1"])
    assert session.prepare() == ["Second"]
    session.commit()
    assert session.prepare() == []


@pytest.mark.parametrize("late_at_end", [False, True])
def test_cursor_uses_native_order_without_submit_hooks_and_allows_a_new_revision(
    tmp_path: Path, late_at_end: bool
) -> None:
    session = NativeSession(tmp_path)
    initial = ("init", 1796981240000, "Use npm.", "Use npm.")
    old = ("old", 1796981240001, "Use pnpm.", "Use pnpm.")
    correction = ("bun", 1796981240002, "Use Bun.", "Use Bun.")
    reverted = ("revert", 1796981240003, "Use pnpm.", "Use pnpm again.")

    # A duplicate JSONL mirror must not start an independent memory job.
    session.export.write_text(json.dumps({"role": "user", "message": {"content": "Stale duplicate"}}) + "\n")
    session.write([initial])
    session.complete("init")
    assert session.prepare() == ["Use npm."]
    session.commit()
    session.write([(*old[:3], None), correction])
    session.complete("bun")
    assert session.prepare(0) == []
    session.commit()
    assert session.prepare() == ["Use Bun."]
    assert session.prepare() == ["Use Bun."]
    session.commit()

    session.write([correction, old] if late_at_end else [old, correction])
    session.complete("old")
    assert session.prepare() == []
    session.commit()
    session.write([reverted])
    session.complete("revert")
    assert session.prepare() == ["Use pnpm."]
    session.commit()
    assert session.prepare() == []


def test_cursor_migrates_a_verified_export_without_reprocessing_known_history(tmp_path: Path) -> None:
    session = NativeSession(tmp_path)
    initial = ("init", 1796981240000, "Use npm.", "Use npm.")
    unread = ("new", 1796981240001, "Use Bun.", "Use Bun.")
    session.export.write_text(
        "\n".join(json.dumps({"role": role, "message": {"content": "Use npm."}}) for role in ("user", "assistant"))
        + "\n"
    )
    native_source = session.source
    session.source = CursorTranscriptSource(tmp_path / "logs")
    assert session.prepare() == ["Use npm."]
    session.commit()
    session.source = native_source
    session.write([initial, unread])
    session.complete("new")
    assert session.prepare() == ["Use Bun."]
    session.commit()
    assert session.prepare() == []


def test_cursor_native_tool_round_does_not_mark_the_reply_as_read(tmp_path: Path) -> None:
    session = NativeSession(tmp_path)
    identity = ("current", 1796981240000, "Check the lockfile.")
    partial: list[dict[str, object]] = [
        {
            "role": "assistant",
            "content": [
                {"type": "text", "text": "I will check."},
                {"type": "tool-call", "toolName": "read", "input": "bun.lock"},
            ],
        },
        {"role": "tool", "content": [{"type": "tool-result", "toolCallId": "file"}]},
    ]
    for output in (partial[:1], partial):
        session.write([(*identity, output)])
        assert session.prepare() == []
        session.commit()
    session.write([
        (*identity, [*partial, {"role": "assistant", "content": [{"type": "text", "text": "Keep bun.lock."}]}])
    ])
    session.complete("current", "Keep bun.lock.")
    assert session.prepare() == ["Check the lockfile."]
    assert "Keep bun.lock." in (session.out / "1.jsonl").read_text()
    assert '"tool_use"' in (session.out / "1_full.jsonl").read_text()
    session.commit()
    assert session.prepare() == []


def test_cursor_native_removes_receipt_only_after_cursor_is_committed(tmp_path: Path) -> None:
    session = NativeSession(tmp_path)
    session.source.bind_workspace(tmp_path)
    receipt = tmp_path / ".cursor-submissions" / prompt_digest("chat") / f"{prompt_digest('done')}.json"
    receipt.parent.mkdir(parents=True)
    receipt.write_text("{}")
    session.write([("done", 1796981240000, "Use Bun.", "Use Bun.")])
    session.complete("done")
    assert session.prepare() == ["Use Bun."]
    assert session.prepare() == ["Use Bun."]
    assert receipt.is_file()
    session.commit()
    assert session.prepare() == []
    assert not receipt.exists()


@pytest.mark.parametrize("window", ["ide", "agent"])
@pytest.mark.parametrize("status", ["aborted", "error"])
def test_cursor_native_skips_cancelled_reply_with_saved_text(tmp_path: Path, window: str, status: str) -> None:
    session = NativeSession(tmp_path)
    session.source.bind_workspace(tmp_path)
    event = {
        "conversation_id": "chat",
        "generation_id": "stopped",
        "transcript_path": str(session.export) if window == "ide" else None,
    }
    stopped = ("stopped", 1796981240000, "Restore the old preference.", "I was about to restore it…")
    finish_prompt(tmp_path, {**event, "status": status})
    session.write([stopped])
    assert session.prepare() == []
    session.commit()
    session.write([stopped, ("next", 1796981240001, "Keep the newest preference.", "Will do.")])
    finish_prompt(tmp_path, {**event, "generation_id": "next", "status": "completed"})
    assert session.prepare() == ["Keep the newest preference."]
    session.commit()
    assert session.prepare() == []


def test_cursor_native_early_stop_waits_for_the_saved_final_reply(tmp_path: Path) -> None:
    session = NativeSession(tmp_path)
    session.source.bind_workspace(tmp_path)
    event = {"conversation_id": "chat", "generation_id": "first", "status": "completed"}
    first = ("first", 1796981240000, "Keep bun.lock.")
    partial: dict[str, object] = {
        "role": "assistant",
        "content": [{"type": "text", "text": "Let me check."}],
        "providerOptions": {"cursor": {"modelProviderMessageId": "first"}},
    }
    finish_prompt(tmp_path, event)
    session.write([(*first, [partial])])
    assert session.prepare() == []
    session.commit()
    session.write([(*first, "Keep bun.lock as the standing rule.")])
    assert session.prepare() == ["Keep bun.lock."]
    session.commit()
    assert session.prepare() == []


def test_cursor_native_missing_stop_recovers_the_saved_reply(tmp_path: Path) -> None:
    session = NativeSession(tmp_path)
    event = {"conversation_id": "chat", "generation_id": "first"}
    first = ("first", 1796981240000, "Keep bun.lock.")
    final = "Keep bun.lock as the standing rule."
    partial: dict[str, object] = {"role": "assistant", "content": [{"type": "text", "text": "Let me check."}]}
    record_response(tmp_path, {**event, "text": final})
    session.write([(*first, [partial])])
    assert session.prepare() == []
    session.commit()
    session.write([(*first, final)])
    assert session.prepare() == ["Keep bun.lock."]
    session.commit()
    assert session.prepare() == []


@pytest.mark.parametrize("has_stop", [False, True])
def test_cursor_native_worker_waits_until_the_response_digest_matches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, has_stop: bool
) -> None:
    session = NativeSession(tmp_path)
    event = {"conversation_id": "chat", "generation_id": "first", "status": "completed"}
    first = ("first", 1796981240000, "Keep bun.lock.")
    final = "Keep bun.lock as the standing rule."
    partial: dict[str, object] = {
        "role": "assistant",
        "content": [{"type": "text", "text": "Let me check."}],
        "providerOptions": {"cursor": {"modelProviderMessageId": "first"}},
    }
    receipt = record_response(tmp_path, {**event, "text": final})
    if has_stop:
        finish_prompt(tmp_path, event)
        receipt = completed_receipt(tmp_path, event)
    session.write([(*first, [partial])])
    monkeypatch.setattr(CursorTranscriptSource, "native_session_path", lambda *_: session.store)
    observed = []

    def flush(_delay: float) -> None:
        assert session.prepare() == []
        observed.append("waiting")
        session.write([(*first, final)])

    monkeypatch.setattr("memu.hosts.cursor.submissions.time.sleep", flush)
    assert receipt is not None
    assert wait_for_transcript(receipt, "chat", session_dir=str(tmp_path / "logs"))
    assert observed == ["waiting"]
    assert session.prepare() == ["Keep bun.lock."]
    session.commit()
    assert session.prepare() == []


def test_cursor_native_unknown_completion_does_not_block_newer_turn(tmp_path: Path) -> None:
    session = NativeSession(tmp_path)
    session.source.bind_workspace(tmp_path)
    event = {"conversation_id": "chat", "status": "completed"}
    unknown = ("unknown", 1796981240000, "Restore pnpm.", "This could be a partial reply.")
    newest = ("new", 1796981240001, "Use Bun.", "Bun is the final default.")
    session.write([unknown])
    assert session.prepare() == []
    session.commit()
    session.write([unknown, newest])
    finish_prompt(tmp_path, {**event, "generation_id": "new"})
    assert session.prepare() == ["Use Bun."]
    session.commit()
    record_response(tmp_path, {**event, "generation_id": "unknown", "text": unknown[3]})
    assert session.prepare() == []


def test_cursor_native_cancelled_turn_does_not_advance_the_same_millisecond_boundary(tmp_path: Path) -> None:
    session = NativeSession(tmp_path)
    stamp = 1796981240000
    original = ("original", stamp, "Use npm.", "OK.")
    waiting = ("waiting", stamp, "Use Bun.", "Bun is the new default.")
    cancelled = ("cancelled", stamp, "Restore pnpm.", "Checking…")
    session.write([original])
    session.complete("original")
    assert session.prepare() == ["Use npm."]
    session.commit()

    session.write([original, waiting, cancelled])
    finish_prompt(tmp_path, {"conversation_id": "chat", "generation_id": "cancelled", "status": "aborted"})
    assert session.prepare() == []
    session.commit()
    session.complete("waiting")
    assert session.prepare() == ["Use Bun."]
    session.commit()
    assert session.prepare() == []


def _export(*turns: tuple[str, str]) -> str:
    return "".join(
        json.dumps({"role": role, "message": {"content": text}}) + "\n"
        for prompt, reply in turns
        for role, text in (("user", prompt), ("assistant", reply))
    )


@pytest.mark.parametrize("legacy", [False, True])
def test_cursor_native_with_hookless_successful_export(tmp_path: Path, legacy: bool) -> None:
    session = NativeSession(tmp_path)
    initial = ("old", 1796981239000, "Past.", "OK.")
    if legacy:
        key = session.export.relative_to(tmp_path / "logs").as_posix()
        session.manifest.write_text(json.dumps({key: {"lines": 3}}))
    session.write([initial, ("a", 1796981240000, "Monday.", "OK."), ("b", 1796981240001, "Wednesday.", "Done.")])
    end = '{"type":"turn_ended","status":"success"}\n'
    prefix = _export(("Past.", "OK.")) + end if legacy else ""
    session.export.write_text(prefix + _export(("Monday.", "OK.")) + end)
    session.complete("b")
    assert session.prepare() == ["Monday.", "Wednesday."]
    session.commit()
    session.complete("a")
    assert session.prepare() == []


@pytest.mark.parametrize("case", ["aborted", "error", "mismatch", "pending", "duplicate", "ambiguous", "cancelled"])
def test_cursor_native_cannot_borrow_an_export_completion(tmp_path: Path, case: str) -> None:
    session = NativeSession(tmp_path)
    pair = ("Monday.", "OK.")
    turns = [("a", 1796981240000, *pair)]
    if case == "ambiguous":
        turns.append(("b", 1796981240001, *pair))
    session.write(turns)
    status = case if case in {"aborted", "error"} else "success"
    end = json.dumps({"type": "turn_ended", "status": status}) + "\n"
    text = _export(("Monday.", "OK. Done.") if case == "mismatch" else pair)
    if case != "pending":
        text += end
    if case == "cancelled":
        finish_prompt(tmp_path, {"conversation_id": "chat", "generation_id": "a", "status": "aborted"})
    session.export.write_text(text * (2 if case == "duplicate" else 1))
    assert session.prepare() == []
    assert not (session.out / "1_full.jsonl").exists()


@pytest.mark.parametrize("legacy", [True, False])
@pytest.mark.parametrize("shortened", [True, False])
def test_cursor_edit_before_first_native_read(tmp_path: Path, legacy: bool, shortened: bool) -> None:
    session = NativeSession(tmp_path)
    original = [("Release on Monday.", "Monday.")]
    if shortened:
        original.append(("Check the calendar.", "OK."))
    end = json.dumps({"type": "turn_ended", "status": "success"}) + "\n"
    session.export.write_text("".join(_export(turn) + end for turn in original))
    if legacy:
        key = session.export.relative_to(tmp_path / "logs").as_posix()
        session.manifest.write_text(json.dumps({key: {"lines": 3 * len(original)}}))
    else:
        native = session.source
        session.source = CursorTranscriptSource(tmp_path / "logs", submissions_base=tmp_path)
        assert session.prepare() == [prompt for prompt, _ in original]
        session.commit()
        session.source = native

    event = {"conversation_id": "chat", "generation_id": "edit", "transcript_path": str(session.export)}
    edit = ("edit", 1796981240000, "Release on Tuesday.", "Tuesday.")
    submissions.record_prompt(tmp_path, event, edit[2])
    session.export.write_text(_export((edit[2], edit[3])) + end)
    session.write([edit])
    session.complete("edit", edit[3])
    assert session.prepare(0) == []
    session.commit()
    for _ in range(2):
        assert session.prepare() == ["Release on Tuesday."]
        assert "Tuesday." in (session.out / "1.jsonl").read_text()
    session.commit()
    assert session.prepare() == []
    session.write([edit, ("next", edit[1] + 1, "Check the release.", "Checked.")])
    session.complete("next")
    assert session.prepare() == ["Check the release."]


@pytest.mark.parametrize("append", [True, False])
def test_cursor_markerless_stop_waits_for_matching_reply(tmp_path: Path, append: bool) -> None:
    session = NativeSession(tmp_path)
    session.source = CursorTranscriptSource(tmp_path / "logs", submissions_base=tmp_path)
    original = _export(("Use npm.", "Noted."))
    session.export.write_text(original)
    assert session.prepare() == ["Use npm."]
    session.commit()
    prefix = original if append else ""
    event = {"conversation_id": "chat", "generation_id": "new", "transcript_path": str(session.export)}
    prompt = "Which tool should we use?"
    submissions.record_prompt(tmp_path, event, prompt)
    session.export.write_text(prefix + _export((prompt, "Checking…")))
    session.complete("new")
    assert session.prepare() == []
    session.commit()
    record_response(tmp_path, {**event, "text": "Use Bun."})
    assert session.prepare() == []
    session.commit()
    session.export.write_text(prefix + _export((prompt, "Use Bun.")))
    assert session.prepare() == [prompt]
    assert "Use Bun." in (session.out / "1.jsonl").read_text()
    session.commit()
    assert session.prepare() == []


def test_cursor_native_migration_while_export_still_shows_old_branch(tmp_path: Path) -> None:
    session = NativeSession(tmp_path)
    native = session.source
    session.source = CursorTranscriptSource(tmp_path / "logs", submissions_base=tmp_path)
    session.export.write_text(_export(("Release on Monday.", "Monday.")))
    assert session.prepare() == ["Release on Monday."]
    session.commit()
    session.source = native
    session.write([("edit", 1796981240000, "Release on Tuesday.", "Tuesday.")])
    session.complete("edit", "Tuesday.")
    assert session.prepare() == ["Release on Tuesday."]
    session.commit()
    assert session.prepare() == []


def test_cursor_first_upgrade_scan_before_edit_hooks_cannot_acknowledge_the_edit(tmp_path: Path) -> None:
    session = NativeSession(tmp_path)
    key = session.export.relative_to(tmp_path / "logs").as_posix()
    session.manifest.write_text(json.dumps({key: {"lines": 2}}))
    session.export.write_text(_export(("Release on Tuesday.", "Tuesday.")))
    session.write([("edit", 1796981240000, "Release on Tuesday.", "Tuesday.")])
    assert session.prepare() == []
    session.commit()
    session.complete("edit", "Tuesday.")
    assert session.prepare() == ["Release on Tuesday."]
    session.commit()
    assert session.prepare() == []


@pytest.mark.parametrize(("marked", "hooked"), [(False, True), (True, True), (True, False)])
def test_cursor_pending_append_does_not_block_an_earlier_confirmed_reply(
    tmp_path: Path, marked: bool, hooked: bool
) -> None:
    session = NativeSession(tmp_path)
    session.source = CursorTranscriptSource(tmp_path / "logs", submissions_base=tmp_path)
    first = {"conversation_id": "chat", "generation_id": "first", "transcript_path": str(session.export)}
    next_event = {**first, "generation_id": "next"}
    end = json.dumps({"type": "turn_ended", "status": "success"}) + "\n" if marked else ""
    if hooked:
        submissions.record_prompt(tmp_path, first, "Use Bun.")
    history = _export(("Use Bun.", "Keep bun.lock.")) + end
    session.export.write_text(history)
    if hooked:
        session.complete("first", "Keep bun.lock.")
    submissions.record_prompt(tmp_path, next_event, "Release on Tuesday.")
    session.export.write_text(history + _export(("Release on Tuesday.", "Checking…")))
    session.complete("next")
    assert session.prepare() == ["Use Bun."]
    assert "Checking" not in (session.out / "1.jsonl").read_text()
    session.commit()
    assert session.prepare() == []
    session.commit()
    session.export.write_text(history + _export(("Release on Tuesday.", "Tuesday.")) + end)
    record_response(tmp_path, {**next_event, "text": "Tuesday."})
    assert session.prepare() == ["Release on Tuesday."]
    session.commit()
    assert session.prepare() == []


@pytest.mark.parametrize("marked", [False, True])
def test_cursor_late_reply_after_streaming_correction_preserves_correction(tmp_path: Path, marked: bool) -> None:
    session = NativeSession(tmp_path)
    session.source = CursorTranscriptSource(tmp_path / "logs", submissions_base=tmp_path)
    old = {"conversation_id": "chat", "generation_id": "old", "transcript_path": str(session.export)}
    new = {**old, "generation_id": "new"}
    end = json.dumps({"type": "turn_ended", "status": "success"}) + "\n" if marked else ""
    submissions.record_prompt(tmp_path, old, "Use npm.")
    submissions.record_prompt(tmp_path, new, "Use Bun.")
    late = _export(("Use npm.", "Keep package-lock.json.")) + end
    session.export.write_text(_export(("Use Bun.", "Checking…")) + late)
    session.complete("new")
    session.complete("old", "Keep package-lock.json.")
    assert session.prepare() == ["Use npm."]
    assert "Checking" not in (session.out / "1.jsonl").read_text()
    session.commit()
    assert session.prepare() == []
    session.commit()
    session.export.write_text(_export(("Use Bun.", "Keep bun.lock.")) + end + late)
    record_response(tmp_path, {**new, "text": "Keep bun.lock."})
    assert session.prepare() == ["Use Bun."]
    assert "package-lock" not in (session.out / "1.jsonl").read_text()
    session.commit()
    assert session.prepare() == []
    session.commit()

    session.export.write_text(session.export.read_text() + late)
    assert session.prepare() == []
    session.commit()
    again = {**old, "generation_id": "switch-back"}
    submissions.record_prompt(tmp_path, again, "Use npm.")
    session.export.write_text(session.export.read_text() + late)
    session.complete("switch-back", "Keep package-lock.json.")
    assert session.prepare() == ["Use npm."]
    session.commit()
    assert session.prepare() == []


def test_cursor_markerless_unknown_reply_does_not_block_correction(tmp_path: Path) -> None:
    session = NativeSession(tmp_path)
    session.source = CursorTranscriptSource(tmp_path / "logs", submissions_base=tmp_path)
    old = {"conversation_id": "chat", "generation_id": "old", "transcript_path": str(session.export)}
    new = {**old, "generation_id": "new"}
    submissions.record_prompt(tmp_path, old, "Use npm.")
    partial = _export(("Use npm.", "Checking…"))
    session.export.write_text(partial)
    session.complete("old")
    assert session.prepare() == []
    session.commit()
    submissions.record_prompt(tmp_path, new, "Use Bun.")
    correction = _export(("Use Bun.", "Use bun.lock."))
    session.export.write_text(partial + correction)
    session.complete("new", "Use bun.lock.")
    assert session.prepare() == ["Use Bun."]
    session.commit()
    session.export.write_text(correction + _export(("Use npm.", "Keep npm.")))
    record_response(tmp_path, {**old, "text": "Keep npm."})
    assert session.prepare() == []


@pytest.mark.parametrize("status", ["aborted", "error"])
def test_cursor_markerless_abort_cannot_become_a_raw_append(tmp_path: Path, status: str) -> None:
    session = NativeSession(tmp_path)
    session.source = CursorTranscriptSource(tmp_path / "logs", submissions_base=tmp_path)
    event = {"conversation_id": "chat", "generation_id": "old", "transcript_path": str(session.export)}
    submissions.record_prompt(tmp_path, event, "Use npm.")
    partial = _export(("Use npm.", "I will check…"))
    session.export.write_text(partial)
    finish_prompt(tmp_path, {**event, "status": status})
    assert session.prepare() == []
    session.commit()
    submissions.record_prompt(tmp_path, {**event, "generation_id": "next"}, "Use Bun.")
    session.export.write_text(partial + _export(("Use Bun.", "Keep bun.lock.")))
    session.complete("next", "Keep bun.lock.")
    assert session.prepare() == ["Use Bun."]
    assert "I will check" not in (session.out / "1.jsonl").read_text()


@pytest.mark.parametrize("followup", [False, True])
@pytest.mark.parametrize("marked", [False, True])
def test_cursor_stop_without_prompt_cannot_commit_partial_text(tmp_path: Path, followup: bool, marked: bool) -> None:
    session = NativeSession(tmp_path)
    session.source = CursorTranscriptSource(tmp_path / "logs", submissions_base=tmp_path)
    event = {"conversation_id": "chat", "generation_id": "old", "transcript_path": str(session.export)}
    end = json.dumps({"type": "turn_ended", "status": "success"}) + "\n" if marked else ""
    history = _export(("Hello", "Hi.")) + end
    session.export.write_text(history)
    assert session.prepare() == ["Hello"]
    session.commit()
    session.export.write_text(history + _export(("Which tool?", "Use Bun")))
    session.complete("old")
    assert session.prepare() == []
    session.commit()
    full = history + _export(("Which tool?", "Use Bun only in tests."))
    if followup:
        new = {**event, "generation_id": "new"}
        submissions.record_prompt(tmp_path, new, "Use pnpm.")
        session.export.write_text(full + _export(("Use pnpm.", "Keep pnpm.")) + end)
        session.complete("new", "Keep pnpm.")
        assert session.prepare() == ["Use pnpm."]
        assert "Use Bun" not in (session.out / "1.jsonl").read_text()
        session.commit()
        record_response(tmp_path, {**event, "text": "Use Bun only in tests."})
    else:
        record_response(tmp_path, {**event, "text": "Use Bun only in tests."})
        assert session.prepare() == []
        session.commit()
        session.export.write_text(full + end)
        assert session.prepare() == ["Which tool?"]
        assert "Use Bun only in tests." in (session.out / "1.jsonl").read_text()
        session.commit()
    assert session.prepare() == []


@pytest.mark.parametrize("before", [True, False])
@pytest.mark.parametrize("source", ["daemon", "composer"])
def test_cursor_legacy_stop_matches_independent_saved_reply(
    tmp_path: Path, before: bool, source: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = NativeSession(tmp_path)
    prompt = "Which tool?"
    reply = "Use Bun only in tests."
    exported = f"<message_address>t2u</message_address>\n<user_query>\n{prompt}\n</user_query>"
    event = {"conversation_id": "chat", "generation_id": "g", "transcript_path": str(session.export)}
    db = tmp_path / "state.vscdb"
    if source == "composer":
        monkeypatch.setenv("CURSOR_STATE_DB", str(db))
        session.source = CursorTranscriptSource(tmp_path / "logs", composer_db=db, submissions_base=tmp_path)
        with sqlite3.connect(db) as conn:
            conn.execute("CREATE TABLE cursorDiskKV (key TEXT PRIMARY KEY, value TEXT)")
    else:
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        (tmp_path / ".cursor").mkdir()
        (tmp_path / ".cursor/agent-host-daemon").symlink_to(tmp_path / "daemon", target_is_directory=True)

    def save(generation: str, text: str, *, completed: bool = True) -> None:
        if source == "daemon":
            session.write([(generation, None, prompt, text if completed else None)])
            return
        with sqlite3.connect(db) as conn:
            for key, value in {
                "composerData:chat": {
                    "status": "completed" if completed else "generating",
                    "latestChatGenerationUUID": generation,
                },
                "bubbleId:chat:entry": {"type": 1, "bubbleId": "entry", "requestId": generation, "text": prompt},
                "bubbleId:chat:entry/s:0": {"type": 2, "bubbleId": "entry/s:0", "text": text},
            }.items():
                conn.execute("INSERT OR REPLACE INTO cursorDiskKV VALUES (?,?)", (key, json.dumps(value)))

    if before:
        submissions.record_prompt(tmp_path, event, prompt)
    session.export.write_text(_export((exported, "Use Bun")))
    save("different", "Use Bun")
    receipt = finish_prompt(tmp_path, {**event, "status": "completed"})
    assert session.prepare() == []
    session.commit()
    save("g", "Use Bun", completed=False)
    assert session.prepare() == []
    session.commit()
    save("g", reply)
    assert session.prepare() == []
    session.commit()
    session.export.write_text(_export((exported, reply)))
    receipt = receipt or completed_receipt(tmp_path, {**event, "status": "completed"})
    assert receipt is not None
    assert wait_for_transcript(receipt, "chat", timeout=0)
    projected = f"<message_address>t2u</message_address>\n\n{prompt}"
    assert session.prepare() == [projected]
    assert reply in (session.out / "1.jsonl").read_text()
    assert session.prepare() == [projected]
    session.commit()
    assert session.prepare() == []


def test_cursor_first_prompt_can_get_its_transcript_path_at_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = NativeSession(tmp_path)
    db = tmp_path / "state.vscdb"
    monkeypatch.setenv("CURSOR_STATE_DB", str(db))
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE cursorDiskKV (key TEXT PRIMARY KEY, value TEXT)")
    event = {"conversation_id": "chat", "generation_id": "first"}
    submissions.record_prompt(tmp_path, event, "Use Bun.")
    session.export.write_text(_export(("Use Bun.", "Only in tests.")) + '{"type":"turn_ended","status":"success"}\n')
    receipt = finish_prompt(tmp_path, {**event, "transcript_path": str(session.export), "status": "completed"})
    assert receipt is not None
    assert wait_for_transcript(receipt, "chat", timeout=0)


@pytest.mark.parametrize("status", ["aborted", "error"])
def test_cursor_unhooked_failed_export_cannot_leak_a_partial_reply(tmp_path: Path, status: str) -> None:
    session = NativeSession(tmp_path)
    failed = _export(("Try Monday.", "Checking…")) + json.dumps({"type": "turn_ended", "status": status}) + "\n"
    session.export.write_text(failed)
    assert session.prepare() == []
    assert not (session.out / "1_full.jsonl").exists()
    session.commit()
    end = '{"type":"turn_ended","status":"success"}\n'
    session.export.write_text(failed + _export(("Use Wednesday.", "Wednesday.")) + end)
    assert session.prepare() == ["Use Wednesday."]
    assert "Checking" not in (session.out / "1_full.jsonl").read_text()


def test_cursor_markerless_reply_can_recover_without_stop(tmp_path: Path) -> None:
    session = NativeSession(tmp_path)
    session.source = CursorTranscriptSource(tmp_path / "logs", submissions_base=tmp_path)
    event = {"conversation_id": "chat", "generation_id": "new", "transcript_path": str(session.export)}
    submissions.record_prompt(tmp_path, event, "Use Bun.")
    record_response(tmp_path, {**event, "text": "Keep bun.lock."})
    session.export.write_text(_export(("Use Bun.", "Keep bun.")))
    assert session.prepare() == []
    session.commit()
    session.export.write_text(_export(("Use Bun.", "Keep bun.lock.")))
    assert session.prepare() == ["Use Bun."]
    session.commit()
    session.complete("new")
    assert session.prepare() == []


def test_cursor_response_before_end_cannot_stage_a_partial_append(tmp_path: Path) -> None:
    session = NativeSession(tmp_path)
    session.source = CursorTranscriptSource(tmp_path / "logs", submissions_base=tmp_path)
    end = json.dumps({"type": "turn_ended", "status": "success"}) + "\n"
    history = _export(("Use npm.", "Noted.")) + end
    session.export.write_text(history)
    assert session.prepare() == ["Use npm."]
    session.commit()
    event = {"conversation_id": "chat", "generation_id": "new", "transcript_path": str(session.export)}
    submissions.record_prompt(tmp_path, event, "Use Bun.")
    record_response(tmp_path, {**event, "text": "Keep bun.lock."})
    session.export.write_text(history + _export(("Use Bun.", "Keep bun.")))
    assert session.prepare() == []
    session.commit()
    session.export.write_text(history + _export(("Use Bun.", "Keep bun.lock.")) + end)
    assert session.prepare() == ["Use Bun."]
    session.commit()
    assert session.prepare() == []


@pytest.mark.parametrize("unsupported", ["missing_identity", "missing_time", "old_manifest", "no_native"])
def test_cursor_legacy_export_is_read_once_when_native_order_is_unavailable(tmp_path: Path, unsupported: str) -> None:
    session = NativeSession(tmp_path)
    first = ("Use npm.", "npm is the default.")
    unread = ("Use Bun.", "Bun is the new default.")
    session.export.write_text(_export(first, unread))
    export_key = session.export.relative_to(tmp_path / "logs").as_posix()
    session.manifest.write_text(json.dumps({export_key: {"lines": 2}}))
    if unsupported == "no_native":
        session.store.unlink()
    else:
        session.write([
            (
                "" if unsupported == "missing_identity" else "init",
                None if unsupported == "missing_time" else 1796981240000,
                *first,
            ),
            ("new", 1796981240001, *unread),
        ])
        if unsupported == "old_manifest":
            with sqlite3.connect(session.store) as db:
                db.execute("UPDATE ItemTable SET value = ?", (json.dumps({"manifestVersion": 1}),))
    assert session.prepare() == ["Use Bun."]
    session.commit()
    assert session.prepare() == []


def test_cursor_upgrade_does_not_drop_new_submission_with_identical_prompt(tmp_path: Path) -> None:
    session = NativeSession(tmp_path)
    first = ("Keep the default.", "Use npm.")
    unread = ("Keep the default.", "Use Bun.")
    session.export.write_text(_export(first, unread))
    export_key = session.export.relative_to(tmp_path / "logs").as_posix()
    session.manifest.write_text(json.dumps({export_key: {"lines": 2}}))
    session.write([("init", 1796981240000, *first), ("new", 1796981240001, *unread)])
    session.complete("new")
    assert session.prepare() == ["Keep the default."]
    assert "Use Bun." in (session.out / "1.jsonl").read_text()
    assert "Use npm." not in (session.out / "1.jsonl").read_text()
    session.commit()
    assert session.prepare() == []


def test_cursor_can_resume_legacy_export_and_switch_back_without_duplicates(tmp_path: Path) -> None:
    session = NativeSession(tmp_path)
    first = ("Use Bun.", "Use Bun for this project.")
    legacy_next = ("Switch to pnpm.", "Use pnpm from now on.")
    native_next = ("Keep the lockfile.", "Keep pnpm-lock.yaml.")
    session.export.write_text(_export(first))
    session.write([("init", 1796981240000, *first)])
    session.complete("init")
    assert session.prepare() == ["Use Bun."]
    session.commit()

    session.write([("init", None, *first)])
    assert session.prepare() == []
    session.commit()
    session.export.write_text(_export(first, legacy_next))
    assert session.prepare() == ["Switch to pnpm."]
    session.commit()
    assert session.prepare() == []
    session.commit()

    session.write([
        ("init", 1796981240000, *first),
        ("legacy", 1796981240001, *legacy_next),
        ("new", 1796981240002, *native_next),
    ])
    session.complete("new")
    assert session.prepare() == ["Keep the lockfile."]
    assert "Switch to pnpm." not in (session.out / "1.jsonl").read_text()
    session.commit()
    assert session.prepare() == []


def test_cursor_waits_for_an_unmatched_native_handoff_without_hiding_other_chats(tmp_path: Path) -> None:
    session = NativeSession(tmp_path)
    session.write([("init", 1796981240000, "Use Bun.", "Use Bun.")])
    session.complete("init")
    assert session.prepare() == ["Use Bun."]
    session.commit()
    old_export = session.export.parent.parent / "other" / "other.jsonl"
    old_export.parent.mkdir()
    old_export.write_text(_export(("Use npm here.", "Noted.")))
    session.export.write_text(_export(("An unrelated rewrite.", "Noted.")))
    session.store.unlink()

    assert session.prepare() == ["Use npm here."]
    session.commit()
    assert session.prepare() == []
    session.commit()
    assert f"native/{session.store.parent.name}" in json.loads(session.manifest.read_text())
    assert session.export.relative_to(tmp_path / "logs").as_posix() not in json.loads(session.manifest.read_text())


def test_cursor_migration_preserves_unread_turn_with_same_native_timestamp(tmp_path: Path) -> None:
    session = NativeSession(tmp_path)
    first = ("Use Bun.", "Use Bun.")
    unread = ("Keep the lockfile.", "Keep bun.lock.")
    session.export.write_text(_export(first, unread))
    key = session.export.relative_to(tmp_path / "logs").as_posix()
    session.manifest.write_text(json.dumps({key: {"lines": 2}}))
    session.write([("init", 1796981240000, *first), ("new", 1796981240000, *unread)])
    session.complete("new")
    assert session.prepare() == ["Keep the lockfile."]
    session.commit()
    assert session.prepare() == []


def test_cursor_temporary_missing_native_store_does_not_replay_stale_export(tmp_path: Path) -> None:
    session = NativeSession(tmp_path)
    head = ("Use Bun.", "Use Bun.")
    stale = ("Use pnpm.", "Use pnpm.")
    session.write([("latest", 1796981240001, *head)])
    session.complete("latest")
    assert session.prepare() == ["Use Bun."]
    session.commit()
    saved = session.manifest.read_text()
    session.export.write_text(_export(head, stale))
    unavailable = session.store.rename(session.store.with_suffix(".offline"))

    assert session.prepare() == []
    session.commit()
    assert session.manifest.read_text() == saved

    with sqlite3.connect(session.store) as db:
        db.execute("CREATE TABLE ItemTable (key TEXT PRIMARY KEY, value TEXT)")
    assert session.prepare() == []
    session.commit()
    assert session.manifest.read_text() == saved

    unavailable.replace(session.store)
    session.write([("latest", 1796981240001, *head), ("older", 1796981240000, *stale)])
    assert session.prepare() == []


@pytest.mark.parametrize("missing_hook", ["response", "stop", None])
def test_cursor_recovers_completed_history_after_native_prompt_compaction(
    tmp_path: Path, missing_hook: str | None
) -> None:
    session = NativeSession(tmp_path)
    first = ("first", 1796981240000, "Always run smoke tests.", "Keep the smoke-test rule.")
    second = ("second", 1796981240001, "Use Bun.", "Keep bun.lock.")
    session.write([first, second], compacted_rows=2)
    for generation, _, _, answer in (first, second):
        if missing_hook == "stop":
            record_response(tmp_path, {"conversation_id": "chat", "generation_id": generation, "text": answer})
        else:
            session.complete(generation, answer if missing_hook is None else None)

    assert session.prepare() == ["Always run smoke tests.", "Use Bun."]
    assert "Keep the smoke-test rule." in (session.out / "1.jsonl").read_text()
    session.commit()

    session.write([first, second])
    assert session.prepare() == []
