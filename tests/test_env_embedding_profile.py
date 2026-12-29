"""``MEMU_EMBED_BATCH_SIZE`` bounds each provider embedding request.

Field origin: DashScope's OpenAI-compatible embedding endpoint rejects batches
larger than 10, while memU's provider default is 64. Host installs need a way
to lower the batch without changing code.
"""

from __future__ import annotations

import pathlib
from collections.abc import Iterator

import pytest

from memu import cli
from memu import env as menv
from memu.app import MemoryService
from memu.cloud import CloudMemoryClient

VARS = (
    "MEMU_EMBED_BATCH_SIZE",
    "MEMU_EMBED_PROVIDER",
    "MEMU_LLM_PROVIDER",
    "MEMU_EMBED_MODEL",
    "MEMU_BASE_URL",
    "MEMU_API_KEY",
)


@pytest.fixture()
def config_file(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> Iterator[pathlib.Path]:
    cfg = tmp_path / "config.env"
    monkeypatch.setenv("MEMU_CONFIG_ENV", str(cfg))
    for var in VARS:
        monkeypatch.delenv(var, raising=False)
    menv.reload()
    yield cfg
    menv.reload()


def test_batch_size_read_from_config(config_file: pathlib.Path) -> None:
    config_file.write_text("MEMU_EMBED_BATCH_SIZE=10\n")
    menv.reload()

    assert menv.embedding_profile()["embed_batch_size"] == 10


def test_environment_batch_size_wins(config_file: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MEMU_EMBED_BATCH_SIZE", "10")
    config_file.write_text("MEMU_EMBED_BATCH_SIZE=64\n")
    menv.reload()

    assert menv.embedding_profile()["embed_batch_size"] == 10


def test_invalid_batch_size_is_rejected(config_file: pathlib.Path) -> None:
    config_file.write_text("MEMU_EMBED_BATCH_SIZE=0\n")
    menv.reload()

    with pytest.raises(menv.ConfigError, match="MEMU_EMBED_BATCH_SIZE"):
        menv.embedding_profile()


def test_absent_batch_size_leaves_provider_default(config_file: pathlib.Path) -> None:
    config_file.write_text("MEMU_DB=/tmp/x.sqlite3\n")
    menv.reload()

    assert "embed_batch_size" not in menv.embedding_profile()


@pytest.mark.parametrize("command", [["commit", "-"], ["memorize", "commit", "run-test"]])
@pytest.mark.parametrize("override", [None, "2"])
def test_cli_commit_respects_batch_size(
    config_file: pathlib.Path, monkeypatch: pytest.MonkeyPatch, command: list[str], override: str | None
) -> None:
    config = config_file.with_suffix(".toml")
    config.write_text('[embedding]\nbatch_size = 10\nmodel = "configured-model"\n', encoding="utf-8")
    monkeypatch.setenv("MEMU_CONFIG", str(config))
    monkeypatch.setenv("MEMU_MEMORY_MODE", "local")
    if override is not None:
        monkeypatch.setenv("MEMU_EMBED_BATCH_SIZE", override)

    args = cli.build_parser().parse_args([*command, "--db", ":memory:", "--embed-model", "cli-model"])
    backend = cli._build_backend(args)
    assert isinstance(backend, MemoryService)
    profile = backend.embedding_profiles["embedding"]
    assert profile.embed_batch_size == (2 if override else 10)
    assert profile.embed_model == "cli-model"


def test_explicit_profile_batch_size_wins(config_file: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MEMU_MEMORY_MODE", "local")
    monkeypatch.setenv("MEMU_EMBED_BATCH_SIZE", "2")
    backend = menv.build_agentic_memory_backend_from_env(
        local_database=":memory:", local_embedding_profile={"provider": "openai", "embed_batch_size": 4}
    )
    assert isinstance(backend, MemoryService)
    assert backend.embedding_profiles["embedding"].embed_batch_size == 4


def test_cli_validates_batch_size_only_in_local_mode(
    config_file: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MEMU_MEMORY_MODE", "local")
    monkeypatch.setenv("MEMU_EMBED_BATCH_SIZE", "0")
    args = cli.build_parser().parse_args(["commit", "-", "--db", ":memory:"])
    with pytest.raises(menv.ConfigError, match="MEMU_EMBED_BATCH_SIZE"):
        cli._build_backend(args)

    monkeypatch.setenv("MEMU_MEMORY_MODE", "cloud")
    monkeypatch.setenv("MEMU_CLOUD_API_KEY", "test-key")
    assert isinstance(cli._build_backend(args), CloudMemoryClient)
