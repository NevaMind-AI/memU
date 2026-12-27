from __future__ import annotations

from typing import Any

from memu.embedding.backends.base import EmbeddingBackend


class OpenRouterEmbeddingBackend(EmbeddingBackend):
    """Backend for OpenRouter's OpenAI-compatible embedding API.

    OpenRouter serves embeddings at ``/api/v1/embeddings`` relative to
    ``https://openrouter.ai``.
    """

    name = "openrouter"
    embedding_endpoint = "/api/v1/embeddings"

    def build_embedding_payload(self, *, inputs: list[str], embed_model: str) -> dict[str, Any]:
        return {"model": embed_model, "input": inputs}
