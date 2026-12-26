"""Hermes pre_llm_call retrieval hook and async prefetch (recall_sync = false default)."""

from __future__ import annotations

import asyncio
import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from memu import config_file
from memu import env as config_env
from memu.hosts.bridging import Layout, self_sessions
from memu.hosts.hermes import prompt_hook
from memu.hosts.hermes.cli import main


def _setup_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    cfg = tmp_path / "settings.toml"
    monkeypatch.setenv("MEMU_CONFIG", str(cfg))
    monkeypatch.setenv("MEMU_CONFIG_ENV", str(tmp_path / "settings.env"))
    monkeypatch.delenv("MEMU_HERMES_RECALL_SYNC", raising=False)
    monkeypatch.delenv("MEMU_BRIDGING_RUN", raising=False)
    config_env.reload()
    return cfg


def test_recall_sync_defaults_to_false_and_reads_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _setup_config(tmp_path, monkeypatch)
    assert prompt_hook.recall_sync_enabled() is False
    assert main(["recall-settings", "--base-dir", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out) == {"recall_sync": False}

    config_file.write_values({"MEMU_HERMES_RECALL_SYNC": "true"})
    config_env.reload()
    assert prompt_hook.recall_sync_enabled() is True
    assert main(["recall-settings", "--base-dir", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out) == {"recall_sync": True}


def test_async_prefetch_default_consumes_previous_turn_and_spawns_next(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _setup_config(tmp_path, monkeypatch)
    base = tmp_path / "hermes-state"
    spawned: list[dict[str, Any]] = []
    monkeypatch.setattr(prompt_hook, "spawn_prefetch", lambda _base, payload: spawned.append(payload))

    event1 = {
        "hook_event_name": "pre_llm_call",
        "session_id": "sess-1",
        "extra": {"turn_id": "turn-1", "user_message": "What editor font do I prefer?"},
    }
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(event1)))
    assert main(["prompt-hook", "--base-dir", str(base)]) == 0
    assert json.loads(capsys.readouterr().out) == {}
    assert len(spawned) == 1
    assert spawned[0]["query"] == "What editor font do I prefer?"
    assert spawned[0]["turn_id"] == "turn-1"

    # Same turn_id within a Hermes tool loop must deduplicate and not re-spawn prefetch.
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(event1)))
    assert main(["prompt-hook", "--base-dir", str(base)]) == 0
    assert json.loads(capsys.readouterr().out) == {}
    assert len(spawned) == 1

    # Simulate background prefetch completing before Turn 2.
    async def fake_retrieve(query: str, *, query_kind: str) -> dict[str, Any]:
        return {
            "hits": [{"text": "User prefers JetBrains Mono.", "score": 0.91}],
            "resources": [],
        }

    monkeypatch.setattr(prompt_hook, "retrieve", fake_retrieve)
    entry = asyncio.run(prompt_hook.run_prefetch(base, spawned[0]))
    assert entry is not None
    assert "Retrieved for the previous prompt" in entry["context"]

    # Turn 2 consumes Turn 1's cached prefetch immediately and schedules Turn 2's prompt.
    event2 = {
        "hook_event_name": "pre_llm_call",
        "session_id": "sess-1",
        "extra": {"turn_id": "turn-2", "user_message": "Configure my terminal"},
    }
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(event2)))
    assert main(["prompt-hook", "--base-dir", str(base)]) == 0
    out2 = json.loads(capsys.readouterr().out)
    assert "JetBrains Mono" in out2["context"]
    assert "Retrieved for the previous prompt" in out2["context"]
    assert len(spawned) == 2
    assert spawned[1]["query"] == "Configure my terminal"

    # Cache entry was consumed once; another turn sees empty until next prefetch finishes.
    assert prompt_hook._read_and_consume_prefetch(base, "sess-1") is None


@pytest.mark.parametrize("finish_order", [(0, 1), (1, 0)])
@pytest.mark.parametrize("second_has_hits", [True, False])
@pytest.mark.parametrize("has_turn_id", [True, False])
def test_late_prefetch_cannot_supply_or_overwrite_the_previous_turn(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    finish_order: tuple[int, int],
    second_has_hits: bool,
    has_turn_id: bool,
) -> None:
    _setup_config(tmp_path, monkeypatch)
    spawned: list[dict[str, Any]] = []
    monkeypatch.setattr(prompt_hook, "spawn_prefetch", lambda _base, payload: spawned.append(payload))

    def submit(prompt: str) -> dict[str, str]:
        event = {"hook_event_name": "pre_llm_call", "session_id": "session", "user_message": prompt}
        if has_turn_id:
            event["turn_id"] = prompt
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(event)))
        assert main(["prompt-hook", "--base-dir", str(tmp_path)]) == 0
        result = json.loads(capsys.readouterr().out)
        assert isinstance(result, dict)
        return result

    async def retrieve(query: str, *, query_kind: str) -> dict[str, Any]:
        hits = [] if query == "second" and not second_has_hits else [{"text": query, "score": 0.9}]
        return {"hits": hits, "resources": []}

    monkeypatch.setattr(prompt_hook, "retrieve", retrieve)
    assert submit("first") == {}
    assert submit("second") == {}
    for index in finish_order:
        asyncio.run(prompt_hook.run_prefetch(tmp_path, spawned[index]))
    if has_turn_id:
        assert submit("second") == {}
        assert len(spawned) == 2

    output = submit("third")
    if second_has_hits:
        assert 'Source prompt (JSON): "second"' in output["context"]
    else:
        assert output == {}
    assert submit("fourth") == {}


def test_empty_prefetch_does_not_write_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _setup_config(tmp_path, monkeypatch)
    base = tmp_path / "hermes-state"

    async def empty_retrieve(query: str, *, query_kind: str) -> dict[str, Any]:
        return {"hits": [], "resources": []}

    monkeypatch.setattr(prompt_hook, "retrieve", empty_retrieve)
    assert asyncio.run(prompt_hook.run_prefetch(base, {"session_id": "s", "turn_id": "t", "query": "hi"})) is None
    assert prompt_hook._read_and_consume_prefetch(base, "s") is None


def test_sync_mode_injects_current_turn_directly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _setup_config(tmp_path, monkeypatch)
    monkeypatch.setenv("MEMU_HERMES_RECALL_SYNC", "true")
    base = tmp_path / "hermes-state"

    async def fake_retrieve(query: str, *, query_kind: str) -> dict[str, Any]:
        assert query == "Database engine choice"
        return {
            "hits": [{"text": "Project uses SQLite WAL mode.", "score": 0.88}],
            "resources": [],
        }

    monkeypatch.setattr(prompt_hook, "retrieve", fake_retrieve)
    monkeypatch.setattr(prompt_hook, "spawn_prefetch", lambda *_a: pytest.fail("sync mode must not spawn prefetch"))
    event = {
        "hook_event_name": "pre_llm_call",
        "session_id": "sess-sync",
        "extra": {"turn_id": "t1", "user_message": "Database engine choice"},
    }
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(event)))
    assert main(["prompt-hook", "--base-dir", str(base)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert "Retrieved for the current prompt." in out["context"]
    assert "SQLite WAL mode" in out["context"]


@pytest.mark.parametrize(
    "case",
    ["bridging_env", "known_worker", "wrong_event", "invalid_json", "empty_prompt"],
)
def test_prompt_hook_fails_open_and_skips_worker_sessions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], case: str
) -> None:
    _setup_config(tmp_path, monkeypatch)
    base = tmp_path / "hermes-state"
    monkeypatch.setattr(prompt_hook, "spawn_prefetch", lambda *_a: pytest.fail("skipped/failed call must not prefetch"))

    if case == "bridging_env":
        monkeypatch.setenv(self_sessions.BRIDGING_RUN_ENV, "1")
        raw = json.dumps({"hook_event_name": "pre_llm_call", "session_id": "u", "extra": {"user_message": "hi"}})
    elif case == "known_worker":
        self_sessions.remember(Layout.default("hermes", base).self_sessions, "worker-1")
        raw = json.dumps({"hook_event_name": "pre_llm_call", "session_id": "worker-1", "extra": {"user_message": "hi"}})
    elif case == "wrong_event":
        raw = json.dumps({"hook_event_name": "on_session_end", "session_id": "u", "extra": {"user_message": "hi"}})
    elif case == "invalid_json":
        raw = "{not json"
    else:
        raw = json.dumps({"hook_event_name": "pre_llm_call", "session_id": "u", "extra": {"user_message": "   "}})

    monkeypatch.setattr(sys, "stdin", io.StringIO(raw))
    assert main(["prompt-hook", "--base-dir", str(base)]) == 0
    assert json.loads(capsys.readouterr().out) == {}
    logs = list((base / "log/hooks/retrieve").glob("*.json"))
    assert len(logs) == 1
