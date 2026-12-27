"""Regression tests for default embedding profile aliasing.

Omitting ``embedding_profiles`` must still expose the ``embedding`` alias so
that ``commit_results`` and ``progressive_retrieve`` can resolve it.
"""

from __future__ import annotations

import pytest

from memu.app import MemoryService
from memu.app.settings import EmbeddingProfilesConfig


def test_default_embedding_profiles_include_alias() -> None:
    config = EmbeddingProfilesConfig()
    assert set(config.profiles) == {"default", "embedding"}
    assert config.profiles["embedding"] is config.profiles["default"]


def test_empty_dict_embedding_profiles_include_alias() -> None:
    config = EmbeddingProfilesConfig.model_validate({})
    assert set(config.profiles) == {"default", "embedding"}
    assert config.profiles["embedding"] is config.profiles["default"]


@pytest.mark.asyncio
async def test_memory_service_default_init_resolves_embedding_alias(monkeypatch: pytest.MonkeyPatch) -> None:
    """Exercise the profile lookup without calling an embedding provider."""

    class FakeEmbeddingClient:
        embed_model = "fake"

        async def embed(self, inputs: list[str]) -> tuple[list[list[float]], None]:
            return [[0.1] * 4 for _ in inputs], None

    monkeypatch.setattr("memu.app.service.build_embedding_client", lambda _config: FakeEmbeddingClient())
    service = MemoryService()

    committed = await service.commit_results(
        recall_files=[
            {
                "name": "prefs",
                "track": "memory",
                "description": "Preferences",
                "content": "I prefer small changes.",
            }
        ]
    )
    assert [file["name"] for file in committed["recall_files"]] == ["prefs"]
    result = await service.progressive_retrieve("small changes")
    assert [file["name"] for file in result["files"]] == ["prefs"]
