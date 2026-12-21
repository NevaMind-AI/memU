from __future__ import annotations

from typing import Any

from memu.embedding.backends.base import EmbeddingBackend


class OpenAIEmbeddingBackend(EmbeddingBackend):
    """Backend for OpenAI-compatible embedding API."""

    name = "openai"
    embedding_endpoint = "/embeddings"

    def build_embedding_payload(self, *, inputs: list[str], embed_model: str) -> dict[str, Any]:
        return {"model": embed_model, "input": inputs}
