"""Shared types for embedding (vectorization) clients.

Embedding clients expose a single capability, :meth:`EmbeddingClient.embed`,
which turns a batch of texts into dense vectors. Each transport (official SDK
or raw HTTP) implements this surface so it can be wrapped or swapped freely.
"""

from __future__ import annotations

from typing import Any


def _embeddings_in_input_order(entries: list[tuple[int | None, list[float]]]) -> list[list[float]]:
    """Use per-request indices when the provider includes them."""
    if all(index is None for index, _ in entries):
        return [vector for _, vector in entries]

    indexed: dict[int, list[float]] = {}
    for index, vector in entries:
        if type(index) is not int or not 0 <= index < len(entries) or index in indexed:
            msg = f"Invalid embedding response index {index!r} for a batch of {len(entries)} vectors"
            raise ValueError(msg)
        indexed[index] = vector
    return [indexed[index] for index in range(len(entries))]


def _extend_embedding_batch(output: list[list[float]], vectors: list[list[float]], expected: int) -> None:
    """Check each request before concatenating responses can hide a count mismatch."""
    if len(vectors) != expected:
        msg = f"Expected {expected} embeddings, got {len(vectors)}"
        raise ValueError(msg)
    output.extend(vectors)


class EmbeddingClient:
    """Base interface for embedding clients."""

    embed_model: str

    async def embed(self, inputs: list[str]) -> tuple[list[list[float]], Any]:
        """Embed ``inputs`` and return ``(vectors, raw_response)``.

        ``raw_response`` carries provider usage metadata (token counts); it may
        be ``None`` for transports that do not expose usage.
        """
        raise NotImplementedError
