"""Defensive handling of malformed or incomplete host transcript records."""

import json
import os
import pathlib
from contextlib import nullcontext

import pytest

from memu.hosts.base import RecordKind
from memu.hosts.bridging.transcripts import prepare_transcripts
from memu.hosts.cursor.sessions import CursorTranscriptSource
from memu.hosts.pi.sessions import PiTranscriptSource
from memu.hosts.workbuddy.sessions import WorkBuddyTranscriptSource


def _pi(content: object, role: object = "assistant") -> str:
    return json.dumps({"type": "message", "message": {"role": role, "content": content}})


def _cursor(blocks: list[dict[str, object]]) -> str:
    return json.dumps({"role": "assistant", "message": {"content": blocks}})


def _workbuddy(blocks: list[dict[str, object]]) -> str:
    return json.dumps({"type": "message", "role": "assistant", "content": blocks})


def test_pi_ignores_unhashable_block_types_and_roles() -> None:
    source = PiTranscriptSource()
    assert source.classify(_pi([{"type": ["text"]}])) is RecordKind.OTHER
    assert source.classify(_pi([{"type": ["text"]}, {"type": "toolCall"}])) is RecordKind.TOOL
    assert (
        source.classify(_pi([{"type": {"unexpected": "text"}}, {"type": "text", "text": "hi"}])) is RecordKind.MESSAGE
    )
    assert source.classify(_pi([{"type": "text", "text": "hi"}], role=["assistant"])) is RecordKind.OTHER


def test_cursor_ignores_unhashable_block_types() -> None:
    source = CursorTranscriptSource()
    assert source.classify(_cursor([{"type": ["text"]}])) is RecordKind.OTHER
    assert source.classify(_cursor([{"type": ["text"]}, {"type": "tool_use"}])) is RecordKind.TOOL
    assert (
        source.classify(_cursor([{"type": {"unexpected": "text"}}, {"type": "text", "text": "hi"}]))
        is RecordKind.MESSAGE
    )


def test_workbuddy_ignores_unhashable_block_types() -> None:
    source = WorkBuddyTranscriptSource()
    assert source.classify(_workbuddy([{"type": ["output_text"]}])) is RecordKind.OTHER
    assert (
        source.classify(_workbuddy([{"type": ["output_text"]}, {"type": "output_text", "text": "hi"}]))
        is RecordKind.MESSAGE
    )


def test_malformed_record_does_not_abort_prepare(tmp_path: pathlib.Path) -> None:
    root = tmp_path / "cursor"
    transcript = root / "project" / "agent-transcripts" / "session.jsonl"
    transcript.parent.mkdir(parents=True)
    good = json.dumps({"role": "user", "message": {"content": [{"type": "text", "text": "hi"}]}})
    transcript.write_text(good + "\n" + _cursor([{"type": ["text"]}]) + "\n", encoding="utf-8")

    prepared = prepare_transcripts(
        CursorTranscriptSource(root),
        out_dir=tmp_path / "sessions",
        manifest_path=tmp_path / "manifest.json",
        max_jobs=10,
        pending_path=tmp_path / "pending.json",
    )

    assert prepared == 1
    assert (tmp_path / "sessions" / "1.jsonl").read_text(encoding="utf-8").splitlines() == [good]


@pytest.mark.parametrize("read_failure", ["missing", "invalid-utf8"])
def test_unreadable_jsonl_session_does_not_abort_prepare(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, read_failure: str
) -> None:
    source = WorkBuddyTranscriptSource(tmp_path / "projects")
    source.root().mkdir()
    unreadable = source.root() / "newer.jsonl"
    healthy = source.root() / "older.jsonl"
    consumed = _workbuddy([{"type": "output_text", "text": "already processed"}])
    recoverable = _workbuddy([{"type": "output_text", "text": "try again"}])
    good = _workbuddy([{"type": "output_text", "text": "healthy session"}])
    unreadable.write_bytes(consumed.encode() + b'\n{"text":"\xff"}\n')
    healthy.write_text(good + "\n", encoding="utf-8")
    os.utime(healthy, (1000, 1000))
    os.utime(unreadable, (2000, 2000))
    out_dir = tmp_path / "sessions"
    manifest = tmp_path / "manifest.json"
    pending = tmp_path / "pending.json"
    previous = {"lines": 1, "last_timestamp": None}
    manifest.write_text(json.dumps({unreadable.name: previous}), encoding="utf-8")
    discover = source.discover

    def discover_before_rename() -> list[pathlib.Path]:
        paths = discover()
        unreadable.rename(tmp_path / "archived.jsonl")
        return paths

    with monkeypatch.context() as patch:
        if read_failure == "missing":
            patch.setattr(source, "discover", discover_before_rename)
        assert prepare_transcripts(source, out_dir, manifest, 10, pending) == 1

    assert f"skipping unreadable transcript {unreadable.name}" in caplog.text
    assert (out_dir / "1.jsonl").read_text(encoding="utf-8").splitlines() == [good]
    staged = json.loads(pending.read_text(encoding="utf-8"))
    assert staged == {unreadable.name: previous, healthy.name: {"lines": 1, "last_timestamp": None}}

    pending.replace(manifest)
    unreadable.write_text(f"{consumed}\n{recoverable}\n", encoding="utf-8")
    os.utime(unreadable, (3000, 3000))
    assert prepare_transcripts(source, out_dir, manifest, 10, pending) == 1
    assert (out_dir / "1.jsonl").read_text(encoding="utf-8").splitlines() == [recoverable]
    assert json.loads(pending.read_text(encoding="utf-8"))[unreadable.name]["lines"] == 2


@pytest.mark.parametrize("split_after", [b"second", b"\xc3"], ids=["partial-json", "partial-utf8"])
def test_partial_jsonl_tail_is_prepared_after_completion(tmp_path: pathlib.Path, split_after: bytes) -> None:
    source = WorkBuddyTranscriptSource(tmp_path / "projects")
    transcript = source.root() / "session.jsonl"
    transcript.parent.mkdir()
    first = _workbuddy([{"type": "output_text", "text": "first"}])
    second = json.dumps(
        {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "second café"}]},
        ensure_ascii=False,
    ).encode()
    split_at = second.index(split_after) + len(split_after)
    transcript.write_bytes(first.encode() + b"\n" + second[:split_at])
    out_dir = tmp_path / "sessions"
    manifest = tmp_path / "manifest.json"
    pending = tmp_path / "pending.json"

    assert prepare_transcripts(source, out_dir, manifest, 10, pending) == 1
    assert (out_dir / "1.jsonl").read_text(encoding="utf-8").splitlines() == [first]
    assert json.loads(pending.read_text(encoding="utf-8"))[transcript.name]["lines"] == 1
    pending.replace(manifest)

    with transcript.open("ab") as handle:
        handle.write(second[split_at:] + b"\n")

    assert prepare_transcripts(source, out_dir, manifest, 10, pending) == 1
    assert (out_dir / "1.jsonl").read_text(encoding="utf-8").splitlines() == [second.decode()]
    assert json.loads(pending.read_text(encoding="utf-8"))[transcript.name]["lines"] == 2
    pending.replace(manifest)
    assert prepare_transcripts(source, out_dir, manifest, 10, pending) == 0


@pytest.mark.parametrize("line_end", [b"\n", b"\r\n", b"\r"], ids=["lf", "crlf", "cr"])
def test_jsonl_keeps_complete_records_without_final_newline(tmp_path: pathlib.Path, line_end: bytes) -> None:
    source = WorkBuddyTranscriptSource(tmp_path)
    transcript = tmp_path / "session.jsonl"
    transcript.write_bytes(line_end.join([b'{"id":1}', b"", b"{broken}", b'{"id":2}']))

    assert source.read_records(transcript) == ['{"id":1}', "{broken}", '{"id":2}']


def test_jsonl_stops_after_reading_the_unterminated_tail(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = WorkBuddyTranscriptSource(tmp_path)
    # A further read after the initial EOF would see the writer's newly appended suffix alone.
    chunks = iter([b'{"id":1}\n', b'{"id":', b"2}\n"])
    monkeypatch.setattr(pathlib.Path, "open", lambda *_args, **_kwargs: nullcontext(chunks))

    assert source.read_records(tmp_path / "session.jsonl") == ['{"id":1}']
