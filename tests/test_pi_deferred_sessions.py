"""A settled Pi turn skipped during cooldown must survive a project switch."""

import argparse
import json
import os
import sys
from pathlib import Path

import pytest

from memu.hosts import host_cli
from memu.hosts.bridging import pipeline
from memu.hosts.pi import memorize_hook


def _append(path: Path, text: str, stamp: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"type": "message", "message": {"role": "user", "content": text}}) + "\n")
    os.utime(path, (stamp, stamp))


@pytest.mark.parametrize("retry", [False, True])
def test_next_admitted_project_includes_deferred_turns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, retry: bool
) -> None:
    root = tmp_path / "sessions"
    a, b = root / "--a--/a.jsonl", root / "--b--/b.jsonl"
    base = tmp_path / "base"
    clock = [10000.0]
    monkeypatch.setattr(memorize_hook.admission.time, "time", lambda: clock[0])
    monkeypatch.setattr(memorize_hook.shutil, "which", lambda _: "pi")
    monkeypatch.setattr(host_cli, "_refresh_retrieval", lambda _: None)
    monkeypatch.setattr(host_cli.events, "flush", lambda: None)
    monkeypatch.setattr(pipeline.templates, "resolve", lambda _name, embedded: embedded)
    monkeypatch.setattr(memorize_hook.subprocess, "Popen", lambda argv, **_: monkeypatch.setattr(sys, "argv", argv[3:]))
    monkeypatch.setenv("MEMU_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("MEMU_MIRROR_DIR", str(tmp_path / "mirror"))
    monkeypatch.delenv("MEMU_BRIDGING_RUN", raising=False)

    class Backend:
        async def list_all_recall_files(self, **kwargs):
            return {"recall_files": [], "next_cursor": None}

        async def commit_results(self, **kwargs):
            return {"recall_files": [], "resources": []}

    monkeypatch.setattr(pipeline, "build_agentic_memory_backend_from_env", Backend)
    seen = []

    def evolve(_agent, layout, **kwargs):
        lines = (layout.sessions / "1.jsonl").read_text(encoding="utf-8").splitlines()
        seen.append([row["message"]["content"] for row in map(json.loads, lines) if "message" in row])
        if retry and len(seen) == 2:
            raise RuntimeError("worker failed")  # noqa: TRY003

    monkeypatch.setattr(host_cli.hooks, "run_agent", evolve)

    def settle(path: Path, provider: str = "local") -> int:
        memorize_hook.launch_background(
            argparse.Namespace(base_dir=str(base)), {"session_file": str(path), "provider": provider, "model": "mock"}
        )
        return memorize_hook.main()

    _append(a, "Spanish", 1)
    assert settle(a) == 0
    _append(a, "English", 2)
    assert settle(a) == 0
    assert settle(a) == 0
    assert seen == [["Spanish"]]
    _append(root / "--a--/unrelated.jsonl", "unrelated", 3)
    other = root / "--c--/c.jsonl"
    _append(other, "other provider", 4)
    assert settle(other, provider="other") == 0
    clock[0] += 1801
    _append(b, "French", 5)
    assert settle(b) == int(retry)
    assert seen[-1] == ["English", "French"]
    if retry:
        clock[0] += 1801
        assert settle(b) == 0
        assert seen[-1] == ["English", "French"]
    clock[0] += 1801
    _append(a, "7+5?", 6)
    assert settle(a) == 0
    assert seen[-1] == ["unrelated", "7+5?"]


def test_partial_commit_and_concurrent_notification_remain_pending(tmp_path: Path) -> None:
    from memu.hosts.bridging.transcripts import prepare_transcripts, promote_session_changes
    from memu.hosts.pi.pending import PiHookSource, pending_dir, remember_session

    root = tmp_path / "sessions"
    a, b = root / "--a--/a.jsonl", root / "--b--"
    b.mkdir(parents=True)
    directory = pending_dir(tmp_path, b, "local", "mock")
    assert directory != pending_dir(tmp_path, b, "local", "other")
    assert directory != pending_dir(tmp_path, tmp_path / "other/sessions/--b--", "local", "mock")
    _append(a, "first", 1)
    _append(a, "second", 2)
    remember_session(directory, a)
    out, manifest, pending = tmp_path / "out", tmp_path / "manifest", tmp_path / "pending"

    def prepare(text: str) -> PiHookSource:
        source = PiHookSource(b, directory)
        assert (
            prepare_transcripts(source, out, manifest, 1, pending, memory_budget_bytes=1, stage_changes_only=True) == 1
        )
        lines = (out / "1.jsonl").read_text(encoding="utf-8").splitlines()
        assert json.loads(lines[-1])["message"]["content"] == text
        promote_session_changes(manifest, pending)
        return source

    prepare("first").acknowledge(manifest)
    source = prepare("second")
    _append(a, "third", 3)
    remember_session(directory, a)
    source.acknowledge(manifest)
    prepare("third").acknowledge(manifest)
    assert not list(directory.glob("*.json"))
