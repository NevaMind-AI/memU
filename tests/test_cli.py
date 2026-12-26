"""CLI surface tests: argument parsing, config mapping, and error paths.

These never construct a MemoryService (no network, no embedding calls); they
exercise the pure argv -> config layer and the pre-service validation in the
handlers.
"""

from __future__ import annotations

import json
import pathlib
from typing import Any

import pytest

from memu import cli
from memu.cli import build_parser, main
from memu.env import ConfigError, database_config


def test_parser_covers_all_entry_points() -> None:
    parser = build_parser()
    for argv in (
        ["retrieve", "query"],
        ["search", "query"],
        ["list-files"],
        ["commit", "payload.json"],
        ["memorize", "prepare", "input.json"],
        ["memorize", "commit", "run-test"],
    ):
        args = parser.parse_args(argv)
        assert callable(args.handler)


def test_database_config_dispatch(tmp_path: pathlib.Path) -> None:
    assert database_config(":memory:") == {"metadata_store": {"provider": "inmemory"}}
    pg = database_config("postgresql://u:p@localhost/db")
    assert pg["metadata_store"]["provider"] == "postgres"
    assert pg["metadata_store"]["dsn"] == "postgresql://u:p@localhost/db"

    db_file = tmp_path / "nested" / "memu.sqlite3"
    sqlite = database_config(str(db_file))
    assert sqlite["metadata_store"]["provider"] == "sqlite"
    assert sqlite["metadata_store"]["dsn"] == f"sqlite:///{db_file}"
    assert db_file.parent.is_dir()  # parent directory is created eagerly

    # A full SQLite URL passes through untouched; treating it as a bare path
    # would double-prefix it into sqlite:///sqlite:////... and silently split
    # the store in two. INSTALL.md's example MEMU_DB is exactly this shape.
    url = database_config("sqlite:////Users/x/.memu/memu.sqlite3")
    assert url["metadata_store"]["dsn"] == "sqlite:////Users/x/.memu/memu.sqlite3"
    uri = "sqlite:///file:notes.db?mode=ro&uri=true"
    assert database_config(uri)["metadata_store"]["dsn"] == uri


def test_database_config_rejects_question_marks_before_mkdir(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    for path in ("notes?personal.db", str(tmp_path / "notes?work.db"), "new/folder?name/notes.db"):
        with pytest.raises(ConfigError, match=r"MEMU_DB.*\?"):
            database_config(path)
    assert not (tmp_path / "new").exists()


def test_cli_rejects_question_mark_in_sqlite_path(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MEMU_MEMORY_MODE", "local")
    monkeypatch.setenv("MEMU_DEBUG", "0")
    assert main(["list-files", "--db", str(tmp_path / "notes?work.db")]) == 1
    assert "SQLite file paths cannot contain '?'" in capsys.readouterr().err
    assert not (tmp_path / "notes").exists()


def test_commit_missing_payload_exits_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["commit", "/definitely/not/a/payload.json"]) == 2
    assert "no such file" in capsys.readouterr().err


def test_commit_forwards_user_and_resources(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = {
        "user": {"user_id": "u1", "agent_id": "a1"},
        "recall_files": [{"name": "profile"}],
        "resource": [{"path": "/workspace/notes.md"}],
    }
    path = tmp_path / "payload.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    received: dict[str, Any] = {}

    class Backend:
        async def commit_results(self, **kwargs: Any) -> dict[str, Any]:
            received.update(kwargs)
            return {"recall_files": [], "resources": []}

    monkeypatch.setattr(cli, "build_agentic_memory_backend_from_env", lambda **kwargs: Backend())

    assert main(["commit", str(path)]) == 0
    assert received == {
        "recall_files": payload["recall_files"],
        "resource": payload["resource"],
        "user": payload["user"],
    }


def test_retrieve_and_list_files_use_selected_backend(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[tuple[str, Any]] = []

    class Backend:
        async def progressive_retrieve(self, query: str) -> dict[str, Any]:
            calls.append(("retrieve", query))
            return {"segments": [], "files": [], "resources": []}

        async def list_all_recall_files(
            self, where: Any = None, *, cursor: str | None = None, limit: int = 100
        ) -> dict[str, Any]:
            calls.append(("list", cursor))
            return {"recall_files": [], "next_cursor": None}

    backend = Backend()
    monkeypatch.setattr(cli, "build_agentic_memory_backend_from_env", lambda **kwargs: backend)

    assert main(["retrieve", "tea"]) == 0
    assert main(["list-files"]) == 0
    assert calls == [("retrieve", "tea"), ("list", None)]
    assert "0 recall file(s)" in capsys.readouterr().out


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
def test_payload_files_may_carry_a_byte_order_mark(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, encoding: str
) -> None:
    """Windows PowerShell 5.1 writes one with Out-File and Set-Content -Encoding utf8."""
    committed: list[Any] = []

    class Backend:
        async def commit_results(self, **kwargs: Any) -> dict[str, Any]:
            committed.append(kwargs["recall_files"])
            return {}

    monkeypatch.setattr(cli, "_build_backend", lambda args: Backend())
    recall_files = [{"name": "drinks", "track": "memory", "content": "café 咖啡"}]
    commit = tmp_path / "results.json"
    commit.write_text(json.dumps({"recall_files": recall_files}, ensure_ascii=False), encoding=encoding)
    assert main(["commit", str(commit)]) == 0
    assert committed == [recall_files]

    session = tmp_path / "session.json"
    session.write_text(
        json.dumps({"items": [{"type": "message", "role": "user", "content": "café"}]}), encoding=encoding
    )
    assert cli._read_memorize_input(str(session)).items[0].model_dump()["content"] == "café"
