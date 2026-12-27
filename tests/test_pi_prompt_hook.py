from __future__ import annotations

import argparse
import io
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from memu.hosts import instruction, retrieval
from memu.hosts.pi import hook_install, prompt_hook, query_extraction


def test_owned_extension_install_and_remove(tmp_path, monkeypatch):
    home = tmp_path / "agent"
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(home))
    unrelated = home / "extensions/other.ts"
    unrelated.parent.mkdir(parents=True)
    unrelated.write_text("// user extension", encoding="utf-8")
    rules = home / "AGENTS.md"
    rules.write_text("# My rules\n", encoding="utf-8")
    instruction.install(rules, "memu-pi", skill=True)
    instruction.install_skill(home / "skills", "memu-pi")
    extra = home / "skills/memu-retrieve/notes.txt"
    extra.write_text("user notes", encoding="utf-8")
    before = {path: path.read_bytes() for path in (rules, instruction.skill_path(home / "skills"), extra)}
    target = hook_install.install(tmp_path / "data")
    assert all(path.read_bytes() == content for path, content in before.items())
    original = target.read_text(encoding="utf-8")
    assert "__MEMU_" not in original
    assert "prompt-hook" in original
    assert hook_install.install(tmp_path / "data").read_text(encoding="utf-8") == original
    assert unrelated.read_text(encoding="utf-8") == "// user extension"
    target.write_text("// user extension", encoding="utf-8")
    with pytest.raises(ValueError, match="unowned"):
        hook_install.install(tmp_path / "data")


@pytest.mark.asyncio
async def test_prompt_hook_returns_context_and_log(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MEMU_QUERY_EXTRACT_ENABLED", "true")
    calls = []

    async def retrieve(query, *, query_kind):
        calls.append((query, query_kind))
        return {"hits": [{"text": "An independently meaningful memory"}], "resources": []}

    def failed_extraction(*args, **kwargs):
        raise ValueError("invalid extraction")  # noqa: TRY003

    monkeypatch.setattr(query_extraction, "_extract", failed_extraction)
    monkeypatch.setattr(prompt_hook, "retrieve", retrieve)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"prompt": "a" * 2100, "session_id": "s"})))
    assert await prompt_hook.prompt_hook(argparse.Namespace(base_dir=str(tmp_path))) == 0
    result = json.loads(capsys.readouterr().out)
    assert "An independently meaningful memory" in result["context"]
    assert calls == [("a" * 800, "long")]
    trace = json.loads(next((tmp_path / "log/hooks/retrieve").glob("*.json")).read_text(encoding="utf-8"))
    assert trace["query_truncated"] is True
    assert trace["extraction_status"] == "failed"
    assert trace["session_id"] == "s"
    assert trace["returned_counts"] == {"hits": 1, "resources": 0}


@pytest.mark.asyncio
async def test_prompt_hook_serializes_local_timestamps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    created = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
    updated = datetime(2026, 1, 3, 3, 4, tzinfo=UTC)
    timestamps = {"created_at": created, "updated_at": updated}
    search = AsyncMock(
        return_value={
            "segments": [{"recall_file_id": "f1", "text": "A matched memory", "score": 0.9}],
            "files": [{"id": "f1", "description": "Memory source", **timestamps}],
            "resources": [{"caption": "A matched resource", **timestamps}],
        }
    )
    backend = SimpleNamespace(progressive_retrieve=search)
    monkeypatch.setattr(retrieval, "build_agentic_memory_backend_from_env", lambda: backend)
    monkeypatch.setattr(retrieval, "retrieval_min_score", lambda kind: None)
    monkeypatch.setenv("MEMU_QUERY_EXTRACT_ENABLED", "false")
    monkeypatch.setattr("sys.stdin", io.StringIO('{"prompt":"find a memory"}'))

    assert await prompt_hook.prompt_hook(argparse.Namespace(base_dir=str(tmp_path))) == 0
    captured = capsys.readouterr()
    assert not captured.err
    context = json.loads(json.loads(captured.out)["context"].removeprefix(retrieval.CONTEXT_PREFIX))
    trace_path = next((tmp_path / "log/hooks/retrieve").glob("*.json"))
    trace = json.loads(trace_path.read_text(encoding="utf-8"))
    assert trace["status"] == "context_returned"
    for layer in ("hits", "resources"):
        assert context[layer] == trace["retrieve_result"][layer]
        assert context[layer][0]["created_at"] == str(created)
        assert context[layer][0]["updated_at"] == str(updated)


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", ['{"prompt": 4}', '{"prompt":"hello","source":"extension"}', "null"])
async def test_invalid_or_recursive_input_does_not_retrieve(tmp_path, monkeypatch, capsys, payload):
    async def unexpected(*args, **kwargs):
        pytest.fail("Retrieval must not run")

    monkeypatch.setattr(prompt_hook, "retrieve", unexpected)
    monkeypatch.setattr("sys.stdin", io.StringIO(payload))
    await prompt_hook.prompt_hook(argparse.Namespace(base_dir=str(tmp_path)))
    assert json.loads(capsys.readouterr().out) == {"context": None}


@pytest.mark.asyncio
async def test_retrieval_failure_is_logged(tmp_path, monkeypatch, capsys):
    async def failure(*args, **kwargs):
        raise TimeoutError("retrieval timed out")  # noqa: TRY003

    monkeypatch.setattr(prompt_hook, "retrieve", failure)
    monkeypatch.setattr("sys.stdin", io.StringIO('{"prompt":"hello"}'))
    await prompt_hook.prompt_hook(argparse.Namespace(base_dir=str(tmp_path)))
    assert json.loads(capsys.readouterr().out) == {"context": None}
    trace = json.loads(next((tmp_path / "log/hooks/retrieve").glob("*.json")).read_text(encoding="utf-8"))
    assert trace["status"] == "failed"
    assert trace["error_type"] == "TimeoutError"


@pytest.mark.asyncio
async def test_empty_recall_does_not_return_reference(tmp_path, monkeypatch, capsys):
    async def empty(*args, **kwargs):
        return {"hits": [], "resources": []}

    monkeypatch.setattr(prompt_hook, "retrieve", empty)
    monkeypatch.setattr("sys.stdin", io.StringIO('{"prompt":"hello"}'))
    assert await prompt_hook.prompt_hook(argparse.Namespace(base_dir=str(tmp_path))) == 0
    assert json.loads(capsys.readouterr().out) == {"context": None}


@pytest.mark.asyncio
@pytest.mark.parametrize("setting,expected", [(None, True), ("true", True), ("false", False)])
async def test_recall_settings_from_toml(tmp_path, monkeypatch, capsys, setting, expected):
    from memu import env

    source = tmp_path / "config.env"
    monkeypatch.setenv("MEMU_CONFIG_ENV", str(source))
    monkeypatch.delenv("MEMU_CONFIG", raising=False)
    monkeypatch.delenv("MEMU_PI_RECALL_SYNC", raising=False)
    if setting:
        source.with_suffix(".toml").write_text(f"[hosts.pi]\nrecall_sync = {setting}\n", encoding="utf-8")
    env.reload()
    try:
        assert await hook_install._recall_settings(argparse.Namespace()) == 0
        assert json.loads(capsys.readouterr().out) == {"recall_sync": expected}
    finally:
        env.reload()


@pytest.mark.asyncio
async def test_remove_preserves_foreign_extensions(tmp_path, monkeypatch):
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(tmp_path))
    target = hook_install.install(tmp_path / "data")
    await hook_install._remove(argparse.Namespace())
    assert not target.exists()
    await hook_install._remove(argparse.Namespace())
    target.write_text("// user extension", encoding="utf-8")
    with pytest.raises(ValueError, match="unowned"):
        await hook_install._remove(argparse.Namespace())
