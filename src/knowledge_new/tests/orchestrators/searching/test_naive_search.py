from unittest.mock import AsyncMock, patch

import pytest
from application.commands import RunSearch
from application.orchestrators.searching.strategies import naive_search
from application.orchestrators.searching.strategies.naive_search import NaiveSearchOrchestrator
from domain.errors import SecretDecryptError
from domain.models import (
    EmbeddingConfig,
    FoundChunk,
    NaiveSearchConfig,
)
from infrastructure.naive.embedders.strategies import litellm_embedder
from tests.orchestrators.conftest import CRYPTOGRAPHER, seal, sealed_marker


class FakeNaiveRagRepo:
    """In-memory repo for the search flow."""

    def __init__(self, *, embedding_config: EmbeddingConfig | None, found_chunks: list[FoundChunk]):
        self._embedding_config = embedding_config
        self._found_chunks = found_chunks
        self.search_calls: list[dict] = []

    async def get_embedding_config(self, rag_id: int) -> EmbeddingConfig | None:
        return self._embedding_config

    async def search_chunks(
        self, rag_id: int, vector: list[float], limit: int, similarity_threshold: float
    ) -> list[FoundChunk]:
        self.search_calls.append(
            {
                "rag_id": rag_id,
                "vector": vector,
                "limit": limit,
                "similarity_threshold": similarity_threshold,
            }
        )
        return self._found_chunks


class FakeUoW:
    """In-memory unit of work — re-enterable async context manager."""

    def __init__(self, repo: FakeNaiveRagRepo):
        self.naive_rag_repo = repo

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _litellm_response(vector: list[float], prompt_tokens: int | None = None):
    usage = None if prompt_tokens is None else type("Usage", (), {"prompt_tokens": prompt_tokens})()
    return type("Resp", (), {"data": [{"embedding": vector}], "usage": usage})()


@pytest.fixture
def embedding_api():
    """litellm's embedding call, the boundary to the provider's HTTP API."""
    mock = AsyncMock(return_value=_litellm_response([0.1, 0.2, 0.3]))
    with patch.object(litellm_embedder.litellm, "aembedding", mock):
        yield mock


_EMBEDDING_CONFIG = EmbeddingConfig(
    provider="openai",
    api_key="test-key",
    model="text-embedding-3-small",
)


def _make_command(
    *,
    rag_id: int = 1,
    query: str = "find me",
    search_config: NaiveSearchConfig | None = None,
    embedding_api_key: str | None = None,
    **command_fields,
) -> RunSearch:
    if search_config is None:
        search_config = NaiveSearchConfig(search_limit=5, similarity_threshold=0.3)
    return RunSearch(
        rag_id=rag_id,
        query=query,
        search_config=search_config,
        embedding_api_key=embedding_api_key or seal("sk-test"),
        **command_fields,
    )


async def test_search_embeds_the_query_and_returns_the_closest_chunks(embedding_api):
    found_chunks = [
        FoundChunk(order=0, similarity=0.91, text="first hit", source="doc-a"),
        FoundChunk(order=1, similarity=0.84, text="second hit", source="doc-b"),
    ]
    repo = FakeNaiveRagRepo(embedding_config=_EMBEDDING_CONFIG, found_chunks=found_chunks)

    response = await NaiveSearchOrchestrator(FakeUoW(repo), CRYPTOGRAPHER).execute(
        _make_command(query="find me", embedding_api_key=seal("sk-request"))
    )

    assert response.result == found_chunks
    embedding_request = embedding_api.await_args.kwargs
    assert embedding_request["input"] == ["find me"]
    # The key comes from the request, never from the stored embedding config.
    assert embedding_request["api_key"] == "sk-request"
    assert embedding_request["model"] == "text-embedding-3-small"
    assert repo.search_calls == [
        {
            "rag_id": 1,
            "vector": [0.1, 0.2, 0.3],
            "limit": 5,
            "similarity_threshold": 0.3,
        }
    ]


@pytest.mark.parametrize(
    ("provider", "model", "embedding_parameters", "expected"),
    [
        ("cohere", "embed-english-v3.0", {}, {"input_type": "search_query"}),
        (
            "gemini",
            "gemini-embedding-001",
            {"task_type": "retrieval_document"},
            {"task_type": "RETRIEVAL_QUERY"},
        ),
        ("gemini", "gemini-embedding-001", {}, {"task_type": "RETRIEVAL_QUERY"}),
        (
            "google_ai",
            "gemini/gemini-embedding-001",
            {"task_type": "retrieval_document"},
            {"task_type": "RETRIEVAL_QUERY"},
        ),
        # Google's docs: task_type cannot be used with gemini-embedding-2.
        ("gemini", "gemini/gemini-embedding-2", {}, {}),
        (
            "gemini",
            "gemini/gemini-embedding-2-preview",
            {"task_type": "semantic_similarity"},
            {"task_type": "SEMANTIC_SIMILARITY"},
        ),
        ("bedrock", "cohere.embed-english-v3", {}, {}),
    ],
    ids=[
        "cohere",
        "gemini",
        "gemini-without-a-task-type",
        "gemini-alias",
        "gemini-2-without-a-task-type",
        "gemini-2-keeps-its-task-type",
        "other-provider",
    ],
)
async def test_the_query_is_embedded_as_a_query(
    embedding_api, provider, model, embedding_parameters, expected
):
    embedding_config = EmbeddingConfig(provider=provider, model=model)
    repo = FakeNaiveRagRepo(embedding_config=embedding_config, found_chunks=[])

    await NaiveSearchOrchestrator(FakeUoW(repo), CRYPTOGRAPHER).execute(
        _make_command(embedding_parameters=embedding_parameters)
    )

    request = embedding_api.await_args.kwargs
    sent = {k: v for k, v in request.items() if k in ("input_type", "task_type")}
    assert sent == expected


async def test_search_without_an_embedding_key_sends_no_key_to_the_provider(embedding_api):
    # Self-hosted providers (ollama, vLLM, TEI) take no key.
    repo = FakeNaiveRagRepo(embedding_config=_EMBEDDING_CONFIG, found_chunks=[])
    command = RunSearch(
        rag_id=1,
        query="find me",
        search_config=NaiveSearchConfig(search_limit=5, similarity_threshold=0.3),
        embedding_api_key=None,
    )

    await NaiveSearchOrchestrator(FakeUoW(repo), CRYPTOGRAPHER).execute(command)

    assert "api_key" not in embedding_api.await_args.kwargs


async def test_embedding_extra_headers_reach_the_embedding_provider(embedding_api, monkeypatch):
    monkeypatch.setattr(litellm_embedder.settings, "CUSTOM_EMBED_BASE_URL", None)
    repo = FakeNaiveRagRepo(embedding_config=_EMBEDDING_CONFIG, found_chunks=[])

    await NaiveSearchOrchestrator(FakeUoW(repo), CRYPTOGRAPHER).execute(
        _make_command(embedding_extra_headers={"X-Gateway-Key": "resolved-value"})
    )

    assert embedding_api.await_args.kwargs["extra_headers"] == {"X-Gateway-Key": "resolved-value"}


async def test_request_connection_and_settings_reach_the_embedding_provider(
    embedding_api, monkeypatch
):
    monkeypatch.setattr(litellm_embedder.settings, "CUSTOM_EMBED_BASE_URL", None)
    repo = FakeNaiveRagRepo(embedding_config=_EMBEDDING_CONFIG, found_chunks=[])

    await NaiveSearchOrchestrator(FakeUoW(repo), CRYPTOGRAPHER).execute(
        _make_command(
            embedding_connection={"api_base": "http://gateway/v1"},
            embedding_parameters={"dimensions": 256},
        )
    )

    assert embedding_api.await_args.kwargs["api_base"] == "http://gateway/v1"
    assert embedding_api.await_args.kwargs["dimensions"] == 256


async def test_the_main_secret_argument_names_the_key_sent_to_the_embedding_provider(
    embedding_api, monkeypatch
):
    monkeypatch.setattr(litellm_embedder.settings, "CUSTOM_EMBED_BASE_URL", None)
    repo = FakeNaiveRagRepo(embedding_config=_EMBEDDING_CONFIG, found_chunks=[])

    await NaiveSearchOrchestrator(FakeUoW(repo), CRYPTOGRAPHER).execute(
        _make_command(embedding_main_secret_argument="oci_key")
    )

    request = embedding_api.await_args.kwargs
    assert "oci_key" in request
    assert "api_key" not in request


async def test_sealed_header_markers_reach_the_embedding_provider_decrypted(
    embedding_api, monkeypatch
):
    monkeypatch.setattr(litellm_embedder.settings, "CUSTOM_EMBED_BASE_URL", None)
    repo = FakeNaiveRagRepo(embedding_config=_EMBEDDING_CONFIG, found_chunks=[])

    await NaiveSearchOrchestrator(FakeUoW(repo), CRYPTOGRAPHER).execute(
        _make_command(embedding_extra_headers={"X-Gateway-Key": sealed_marker("gateway-token")})
    )

    assert embedding_api.await_args.kwargs["extra_headers"] == {"X-Gateway-Key": "gateway-token"}


@pytest.mark.parametrize(
    ("field", "command_fields"),
    [
        ("embedding API key", {"embedding_api_key": "sk-never-sealed"}),
        (
            "embedding request headers",
            {"embedding_extra_headers": {"X-Key": "epicstaff_secret(sk-never-sealed)"}},
        ),
    ],
    ids=["api-key", "header-marker"],
)
async def test_secret_that_cannot_be_decrypted_fails_the_search_without_its_value(
    embedding_api, field, command_fields
):
    repo = FakeNaiveRagRepo(embedding_config=_EMBEDDING_CONFIG, found_chunks=[])

    with pytest.raises(SecretDecryptError) as raised:
        await NaiveSearchOrchestrator(FakeUoW(repo), CRYPTOGRAPHER).execute(
            _make_command(**command_fields)
        )

    assert embedding_api.await_count == 0
    assert field in str(raised.value)
    assert "sk-never-sealed" not in str(raised.value)


def test_resolved_headers_and_connection_are_kept_out_of_the_command_repr():
    command = _make_command(
        embedding_extra_headers={"X-Gateway-Key": "resolved-secret"},
        llm_extra_headers={"X-Llm-Key": "resolved-llm-secret"},
        embedding_connection={"api_base": "http://user:resolved-emb-password@gw/v1"},
        llm_connection={"aws_access_key_id": "resolved-llm-key-id"},
    )

    for secret in (
        "resolved-secret",
        "resolved-llm-secret",
        "resolved-emb-password",
        "resolved-llm-key-id",
    ):
        assert secret not in repr(command)


async def test_search_reports_embedding_tokens_and_priced_cost(embedding_api, monkeypatch):
    embedding_api.return_value = _litellm_response([0.1], prompt_tokens=250)
    monkeypatch.setattr(naive_search, "embedding_cost", lambda model, tokens: tokens * 2e-8)
    repo = FakeNaiveRagRepo(embedding_config=_EMBEDDING_CONFIG, found_chunks=[])

    response = await NaiveSearchOrchestrator(FakeUoW(repo), CRYPTOGRAPHER).execute(_make_command())

    assert response.usage.embedding_tokens == 250
    assert response.usage.embedding_cost_usd == 250 * 2e-8


async def test_search_reports_null_cost_for_unpriced_embedding_model(embedding_api):
    embedding_api.return_value = _litellm_response([0.1], prompt_tokens=9)
    unpriced = _EMBEDDING_CONFIG.model_copy(update={"model": "no-such-embedding-model"})
    repo = FakeNaiveRagRepo(embedding_config=unpriced, found_chunks=[])

    response = await NaiveSearchOrchestrator(FakeUoW(repo), CRYPTOGRAPHER).execute(_make_command())

    assert response.usage.embedding_tokens == 9
    assert response.usage.embedding_cost_usd is None
