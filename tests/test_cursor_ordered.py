"""The native Cursor store preserves submission identity across rewrites and late replies."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from memu.hosts.bridging.transcripts import prepare_transcripts
from memu.hosts.cursor.sessions import CursorTranscriptSource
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
        self.source = CursorTranscriptSource(root / "logs", daemon_root=root / "daemon")

    @staticmethod
    def _put(db: sqlite3.Connection, value: bytes) -> bytes:
        digest = hashlib.sha256(value)
        db.execute("INSERT OR REPLACE INTO cursorDiskKV VALUES (?,?)", (f"agentKv:blob:{digest.hexdigest()}", value))
        return digest.digest()

    def write(
        self,
        turns: list[tuple[str, int | None, str, str | list[dict[str, object]] | None]],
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
                    body.append({"role": "assistant", "content": [{"type": "text", "text": answer}]})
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


@pytest.mark.parametrize("late_at_end", [False, True])
def test_cursor_uses_native_order_without_hooks_and_allows_a_new_revision(tmp_path: Path, late_at_end: bool) -> None:
    session = NativeSession(tmp_path)
    initial = ("init", 1796981240000, "Use npm.", "Use npm.")
    old = ("old", 1796981240001, "Use pnpm.", "Use pnpm.")
    correction = ("bun", 1796981240002, "Use Bun.", "Use Bun.")
    reverted = ("revert", 1796981240003, "Use pnpm.", "Use pnpm again.")

    # A duplicate JSONL mirror must not start an independent memory job.
    session.export.write_text(json.dumps({"role": "user", "message": {"content": "Stale duplicate"}}) + "\n")
    session.write([initial])
    assert session.prepare() == ["Use npm."]
    session.commit()
    session.write([(*old[:3], None), correction])
    assert session.prepare(0) == []
    session.commit()
    assert session.prepare() == ["Use Bun."]
    assert session.prepare() == ["Use Bun."]
    session.commit()

    session.write([correction, old] if late_at_end else [old, correction])
    assert session.prepare() == []
    session.commit()
    session.write([reverted])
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
    assert session.prepare() == ["Use Bun."]
    assert session.prepare() == ["Use Bun."]
    assert receipt.is_file()
    session.commit()
    assert session.prepare() == []
    assert not receipt.exists()


def _export(*turns: tuple[str, str]) -> str:
    return "".join(
        json.dumps({"role": role, "message": {"content": text}}) + "\n"
        for prompt, reply in turns
        for role, text in (("user", prompt), ("assistant", reply))
    )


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
    assert session.prepare() == ["Keep the lockfile."]
    assert "Switch to pnpm." not in (session.out / "1.jsonl").read_text()
    session.commit()
    assert session.prepare() == []


def test_cursor_waits_for_an_unmatched_native_handoff_without_hiding_other_chats(tmp_path: Path) -> None:
    session = NativeSession(tmp_path)
    session.write([("init", 1796981240000, "Use Bun.", "Use Bun.")])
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
    assert session.prepare() == ["Keep the lockfile."]
    session.commit()
    assert session.prepare() == []


def test_cursor_temporary_missing_native_store_does_not_replay_stale_export(tmp_path: Path) -> None:
    session = NativeSession(tmp_path)
    head = ("Use Bun.", "Use Bun.")
    stale = ("Use pnpm.", "Use pnpm.")
    session.write([("latest", 1796981240001, *head)])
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


def test_cursor_recovers_completed_history_after_native_prompt_compaction(tmp_path: Path) -> None:
    session = NativeSession(tmp_path)
    first = ("first", 1796981240000, "Always run smoke tests.", "Keep the smoke-test rule.")
    second = ("second", 1796981240001, "Use Bun.", "Keep bun.lock.")
    session.write([first, second], compacted_rows=2)

    assert session.prepare() == ["Always run smoke tests.", "Use Bun."]
    assert "Keep the smoke-test rule." in (session.out / "1.jsonl").read_text()
    session.commit()

    session.write([first, second])
    assert session.prepare() == []
