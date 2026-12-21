from __future__ import annotations

from typing import Any

from memu.embedding.backends.base import EmbeddingBackend


class VoyageEmbeddingBackend(EmbeddingBackend):
    """Backend for Voyage AI embedding API.

    Voyage exposes an OpenAI-compatible ``/embeddings`` surface (bearer auth,
    ``{"model", "input"}`` payload, ``data[].embedding`` response) at
    ``https://api.voyageai.com/v1``. See https://docs.voyageai.com/.
    """

    name = "voyage"
    embedding_endpoint = "/embeddings"

    def build_embedding_payload(self, *, inputs: list[str], embed_model: str) -> dict[str, Any]:
        return {"model": embed_model, "input": inputs}
