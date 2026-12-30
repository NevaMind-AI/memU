"""Unit tests for the standalone ``memu.embedding`` package.

These pin the embedding module's contract:

- per-provider backends (openai/jina/voyage/openrouter/doubao) build the right
  payload/endpoint and parse the ``data[].embedding`` response shape.
- the HTTP client falls back to an OpenAI-compatible backend for unknown
  providers and returns ``(vectors, raw_response)``.
- the gateway dispatches on ``client_backend``.
- ``EmbeddingConfig`` resolves per-provider base_url/api_key/model defaults.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

src_path = Path(__file__).parent.parent / "src"
if str(src_path) not in sys.path:
    sys.path.insert(0, str(src_path))

import httpx  # noqa: E402
import pytest  # noqa: E402
from openai import AsyncOpenAI  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from memu.app.settings import EmbeddingConfig  # noqa: E402
from memu.embedding.backends import (  # noqa: E402
    JinaEmbeddingBackend,
    OpenAIEmbeddingBackend,
    OpenRouterEmbeddingBackend,
    VoyageEmbeddingBackend,
)
from memu.embedding.gateway import build_embedding_client  # noqa: E402
from memu.embedding.http_client import HTTPEmbeddingClient  # noqa: E402
from memu.embedding.openai_sdk import OpenAIEmbeddingSDKClient  # noqa: E402


@pytest.mark.parametrize(
    ("backend", "endpoint"),
    [
        (OpenAIEmbeddingBackend(), "/embeddings"),
        (JinaEmbeddingBackend(), "/embeddings"),
        (VoyageEmbeddingBackend(), "/embeddings"),
        (OpenRouterEmbeddingBackend(), "/api/v1/embeddings"),
    ],
)
def test_backend_payload_and_parse(backend, endpoint):
    assert backend.embedding_endpoint == endpoint
    assert backend.default_headers("k") == {"Authorization": "Bearer k"}

    payload = backend.build_embedding_payload(inputs=["a", "b"], embed_model="m")
    assert payload["model"] == "m"
    assert payload["input"] == ["a", "b"]

    parsed = backend.parse_embedding_response({"data": [{"embedding": [0.1, 0.2]}, {"embedding": [0.3, 0.4]}]})
    assert parsed == [[0.1, 0.2], [0.3, 0.4]]


def test_http_client_unknown_provider_falls_back_to_openai():
    client = HTTPEmbeddingClient(base_url="https://x/v1", api_key="k", embed_model="m", provider="grok")
    assert isinstance(client.backend, OpenAIEmbeddingBackend)


def test_http_client_selects_registered_backend():
    client = HTTPEmbeddingClient(base_url="https://api.jina.ai/v1", api_key="k", embed_model="m", provider="jina")
    assert isinstance(client.backend, JinaEmbeddingBackend)


async def test_http_client_embed_returns_vectors_and_raw(monkeypatch):
    captured: dict = {}

    class _FakeResponse:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {"data": [{"embedding": [1.0, 2.0]}], "usage": {"total_tokens": 3}}

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, endpoint, json, headers):
            captured["endpoint"] = endpoint
            captured["json"] = json
            captured["headers"] = headers
            return _FakeResponse()

    import memu.embedding.http_client as http_mod

    monkeypatch.setattr(http_mod.httpx, "AsyncClient", _FakeAsyncClient)

    client = HTTPEmbeddingClient(
        base_url="https://api.voyageai.com/v1", api_key="key", embed_model="voyage-3.5", provider="voyage"
    )
    vectors, raw = await client.embed(["hello"])

    assert vectors == [[1.0, 2.0]]
    assert raw["usage"]["total_tokens"] == 3
    assert captured["endpoint"] == "embeddings"  # leading slash stripped
    assert captured["headers"] == {"Authorization": "Bearer key"}
    assert captured["json"] == {"model": "voyage-3.5", "input": ["hello"]}


async def test_http_client_splits_inputs_into_batches(monkeypatch):
    """A list longer than ``embed_batch_size`` becomes several requests, one client."""
    posted: list[list[str]] = []
    clients: list[object] = []

    class _FakeResponse:
        status_code = 200

        def __init__(self, batch: list[str]):
            self._batch = batch

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "data": [
                    {"index": index, "embedding": [float(ord(self._batch[index]))]}
                    for index in reversed(range(len(self._batch)))
                ]
            }

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            clients.append(self)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, endpoint, json, headers):
            posted.append(json["input"])
            return _FakeResponse(json["input"])

    import memu.embedding.http_client as http_mod

    monkeypatch.setattr(http_mod.httpx, "AsyncClient", _FakeAsyncClient)

    client = HTTPEmbeddingClient(base_url="https://x/v1", api_key="k", embed_model="m", embed_batch_size=2)
    vectors, _ = await client.embed(["a", "b", "c", "d", "e"])

    assert posted == [["a", "b"], ["c", "d"], ["e"]]
    assert vectors == [[float(ord(text))] for text in "abcde"]
    assert len(clients) == 1  # every batch shares one connection pool


async def test_http_client_embed_of_nothing_makes_no_request(monkeypatch):
    """An empty commit must not post an empty ``input`` the provider would reject."""

    built = False

    class _RecordingAsyncClient:
        def __init__(self, *args, **kwargs):
            nonlocal built
            built = True

    import memu.embedding.http_client as http_mod

    monkeypatch.setattr(http_mod.httpx, "AsyncClient", _RecordingAsyncClient)

    client = HTTPEmbeddingClient(base_url="https://x/v1", api_key="k", embed_model="m")
    assert await client.embed([]) == ([], {})
    assert not built


class _StubResponse:
    """Minimal httpx.Response stand-in for the retry tests."""

    def __init__(self, status_code: int, *, headers: dict | None = None):
        self.status_code = status_code
        self.headers = headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            request = httpx.Request("POST", "https://x/v1/embeddings")
            raise httpx.HTTPStatusError(
                str(self.status_code),
                request=request,
                response=httpx.Response(self.status_code, request=request),
            )

    def json(self):
        return {"data": [{"embedding": [1.0]}]}


def _client_over(responses, monkeypatch, **kwargs):
    """Build an HTTPEmbeddingClient whose POSTs replay ``responses`` in order."""
    attempts: list = []

    class _FakeAsyncClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, endpoint, json, headers):
            outcome = responses[len(attempts)]
            attempts.append(outcome)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

    import memu.embedding.http_client as http_mod

    monkeypatch.setattr(http_mod.httpx, "AsyncClient", _FakeAsyncClient)
    monkeypatch.setattr(http_mod.asyncio, "sleep", _no_sleep)
    return HTTPEmbeddingClient(base_url="https://x/v1", api_key="k", embed_model="m", **kwargs), attempts


async def _no_sleep(_seconds):
    return None


async def test_embed_retries_rate_limit_then_succeeds(monkeypatch):
    client, attempts = _client_over([_StubResponse(429, headers={"Retry-After": "0"}), _StubResponse(200)], monkeypatch)
    vectors, _ = await client.embed(["a"])

    assert vectors == [[1.0]]
    assert len(attempts) == 2


async def test_embed_retries_transport_errors(monkeypatch):
    client, attempts = _client_over([httpx.ConnectError("boom"), _StubResponse(200)], monkeypatch)
    vectors, _ = await client.embed(["a"])

    assert vectors == [[1.0]]
    assert len(attempts) == 2


async def test_embed_does_not_retry_terminal_failures(monkeypatch):
    """A 401 fails the same way every time; burning attempts only delays it."""
    client, attempts = _client_over([_StubResponse(401)] * 3, monkeypatch)

    with pytest.raises(httpx.HTTPStatusError):
        await client.embed(["a"])
    assert len(attempts) == 1


async def test_embed_surfaces_the_provider_error_once_retries_are_exhausted(monkeypatch):
    client, attempts = _client_over([_StubResponse(503)] * 3, monkeypatch, max_attempts=3)

    with pytest.raises(httpx.HTTPStatusError):
        await client.embed(["a"])
    assert len(attempts) == 3


def test_embed_batch_size_defaults_to_batching_and_is_plumbed_to_both_backends():
    # A default of 1 silently turned each batched call into N sequential requests.
    assert EmbeddingConfig().embed_batch_size == 64

    httpx_client = build_embedding_client(EmbeddingConfig(client_backend="httpx", embed_batch_size=8))
    assert httpx_client.embed_batch_size == 8

    sdk = build_embedding_client(EmbeddingConfig(client_backend="sdk", embed_batch_size=8))
    assert sdk.batch_size == 8

    with pytest.raises(ValidationError):
        EmbeddingConfig(embed_batch_size=0)


def test_gateway_builds_sdk_and_httpx_clients():
    sdk = build_embedding_client(EmbeddingConfig(provider="openai", api_key="k", client_backend="sdk"))
    assert isinstance(sdk, OpenAIEmbeddingSDKClient)

    httpx_client = build_embedding_client(EmbeddingConfig(provider="jina", api_key="k", client_backend="httpx"))
    assert isinstance(httpx_client, HTTPEmbeddingClient)
    assert isinstance(httpx_client.backend, JinaEmbeddingBackend)


@pytest.mark.parametrize("backend", ["sdk", "httpx"])
@pytest.mark.parametrize(
    ("provider", "configured_key", "variable", "value", "expected"),
    [
        ("openai", None, "OPENAI_API_KEY", "test-openai-token", "test-openai-token"),
        ("jina", None, "JINA_API_KEY", "test-jina-token", "test-jina-token"),
        ("voyage", None, "VOYAGE_API_KEY", "test-voyage-token", "test-voyage-token"),
        ("doubao", None, "ARK_API_KEY", "test-ark-token", "test-ark-token"),
        ("openrouter", None, "OPENROUTER_API_KEY", "test-openrouter-token", "test-openrouter-token"),
        ("openai", "TEST_EMBED_KEY", "TEST_EMBED_KEY", "test-custom-token", "test-custom-token"),
        ("openai", "literal-token", "OPENAI_API_KEY", "unused-default-token", "literal-token"),
        ("openai", "ollama", "ollama", None, "ollama"),
        ("openai", "LOCAL_LITERAL", "LOCAL_LITERAL", "", "LOCAL_LITERAL"),
        ("openai", "", "OPENAI_API_KEY", "unused-default-token", ""),
    ],
)
def test_gateway_resolves_embedding_api_key(
    backend: str,
    provider: str,
    configured_key: str | None,
    variable: str,
    value: str | None,
    expected: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if value is None:
        monkeypatch.delenv(variable, raising=False)
    else:
        monkeypatch.setenv(variable, value)
    config = (
        EmbeddingConfig(provider=provider, client_backend=backend)
        if configured_key is None
        else EmbeddingConfig(provider=provider, client_backend=backend, api_key=configured_key)
    )
    original_key = config.api_key

    client = build_embedding_client(config)

    assert client.api_key == expected
    assert config.api_key == original_key


def test_gateway_rejects_unknown_backends():
    with pytest.raises(ValueError, match="Unknown embedding client_backend"):
        build_embedding_client(EmbeddingConfig(client_backend="nope"))


def test_embedding_config_provider_defaults():
    jina = EmbeddingConfig(provider="jina")
    assert jina.base_url == "https://api.jina.ai/v1"
    assert jina.api_key == "JINA_API_KEY"
    assert jina.embed_model == "jina-embeddings-v3"

    voyage = EmbeddingConfig(provider="voyage")
    assert voyage.base_url == "https://api.voyageai.com/v1"
    assert voyage.api_key == "VOYAGE_API_KEY"
    assert voyage.embed_model == "voyage-3.5"

    # Explicit values always survive the provider-default merge.
    explicit = EmbeddingConfig(provider="jina", base_url="https://proxy/v1", api_key="real", embed_model="custom")
    assert explicit.base_url == "https://proxy/v1"
    assert explicit.api_key == "real"
    assert explicit.embed_model == "custom"


@pytest.mark.parametrize("inputs", [[], ["a"], ["a", "b"], ["a", "b", "c"]])
async def test_sdk_embed_empty_and_batched_inputs(inputs: list[str]) -> None:
    """An empty SDK batch is a no-op; nonempty batches retain their responses."""
    posted: list[list[str]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        batch = json.loads(request.content)["input"]
        posted.append(batch)
        if not batch:
            return httpx.Response(400, json={"error": {"message": "input must not be empty"}})
        return httpx.Response(
            200,
            json={
                "object": "list",
                "model": "m",
                "data": [
                    {"object": "embedding", "index": i, "embedding": [float(ord(batch[i]))]}
                    for i in reversed(range(len(batch)))
                ],
                "usage": {"prompt_tokens": len(batch), "total_tokens": len(batch)},
            },
        )

    client = OpenAIEmbeddingSDKClient(
        base_url="https://embedding.test/v1", api_key="test", embed_model="m", batch_size=2
    )
    await client.client.close()
    async with AsyncOpenAI(
        base_url="https://embedding.test/v1",
        api_key="test",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)),
    ) as sdk:
        client.client = sdk
        vectors, raw = await client.embed(inputs)

    assert posted == [inputs[i : i + 2] for i in range(0, len(inputs), 2)]
    assert vectors == [[float(ord(text))] for text in inputs]
    if inputs:
        assert raw is not None
        assert raw.usage.total_tokens == len(posted[-1])
    else:
        assert raw is None


@pytest.mark.parametrize("backend", ["httpx", "sdk"])
@pytest.mark.parametrize("first_count", [1, 3])
async def test_embedding_count_is_checked_per_request(
    monkeypatch: pytest.MonkeyPatch, backend: str, first_count: int
) -> None:
    """A short response and a long one can still add up to the right total."""
    posted: list[list[str]] = []

    async def respond(self: httpx.AsyncClient, request: httpx.Request, **kwargs: object) -> httpx.Response:
        posted.append(json.loads(request.content)["input"])
        count = first_count if len(posted) == 1 else 3 - first_count
        return httpx.Response(
            200,
            request=request,
            json={
                "object": "list",
                "model": "m",
                "data": [{"object": "embedding", "index": index, "embedding": [0.1]} for index in range(count)],
                "usage": {"prompt_tokens": 2, "total_tokens": 2},
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", respond)
    client = build_embedding_client(
        EmbeddingConfig(
            client_backend=backend, embed_batch_size=2, base_url="https://embedding.test/v1", api_key="test"
        )
    )
    try:
        with pytest.raises(ValueError, match=f"Expected 2 embeddings, got {first_count}"):
            await client.embed(["a", "b", "c"])
    finally:
        if isinstance(client, OpenAIEmbeddingSDKClient):
            await client.client.close()

    assert posted == [["a", "b"]]


@pytest.mark.parametrize("indices", [[0, 0], [0, 2], [None, 1], [False, 1]])
def test_backend_rejects_invalid_embedding_indices(indices: list[int | None]) -> None:
    data = {"data": [{"index": index, "embedding": [0.1]} for index in indices]}
    with pytest.raises(ValueError, match="Invalid embedding response index"):
        OpenAIEmbeddingBackend().parse_embedding_response(data)
