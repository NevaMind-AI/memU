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
async def test_memory_service_default_init_resolves_embedding_alias() -> None:
    """No-arg MemoryService must not raise KeyError for the embedding profile."""
    service = MemoryService()
    # The pool should resolve both names without KeyError.
    # We inject a fake after init to avoid real network calls.
    class Fake:
        embed_model = "fake"

        async def embed(self, inputs: list[str]) -> tuple[list[list[float]], None]:
            return [[0.1] * 4 for _ in inputs], None

    fake = Fake()
    service._embedding_pool._cache["default"] = fake
    service._embedding_pool._cache["embedding"] = fake

    # These used to raise KeyError: "Unknown embedding profile 'embedding'"
    await service.commit_results(recall_files=[{
        "name": "prefs",
        "track": "memory",
        "description": "Preferences",
        "content": "I prefer small changes.",
    }])
    result = await service.progressive_retrieve("small changes")
    assert isinstance(result, dict)
