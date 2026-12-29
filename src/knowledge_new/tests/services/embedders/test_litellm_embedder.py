import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import anyio
import httpx
import pytest
from domain.enums import EmbeddingPurpose
from domain.errors import EmbeddingError
from infrastructure.naive.embedders import build_embedder
from infrastructure.naive.embedders.strategies import litellm_embedder
from tests.services.embedders.conftest import make_config


def _response(embeddings: list[list[float]], prompt_tokens: int | None = None):
    usage = None if prompt_tokens is None else type("Usage", (), {"prompt_tokens": prompt_tokens})()
    return type("Resp", (), {"data": [{"embedding": e} for e in embeddings], "usage": usage})()


@pytest.fixture
def litellm_api():
    """litellm's embedding call, the boundary to the provider's HTTP API."""
    mock = AsyncMock(return_value=_response([[0.1, 0.2, 0.3]]))
    with patch.object(litellm_embedder.litellm, "aembedding", mock):
        yield mock


@pytest.fixture
def no_endpoint_overrides(monkeypatch):
    monkeypatch.setattr(litellm_embedder.settings, "CUSTOM_EMBED_BASE_URL", None)


def _embedder(provider: str = "openai", **config_overrides):
    config = make_config(provider).model_copy(update=config_overrides)
    return build_embedder(provider, "sk-test", config)


async def test_embed_sends_one_line_text_to_the_provider_and_returns_its_vector(
    litellm_api, no_endpoint_overrides
):
    result = await _embedder(model="text-embedding-3-small").embed(
        "hello\nworld", EmbeddingPurpose.DOCUMENT
    )

    assert result.vector == [0.1, 0.2, 0.3]
    request = litellm_api.await_args.kwargs
    assert request == {
        "input": ["hello world"],
        "api_key": "sk-test",
        "model": "text-embedding-3-small",
        "custom_llm_provider": "openai",
    }


async def test_embed_returns_empty_list_when_provider_returns_no_data(litellm_api):
    litellm_api.return_value = _response([])

    assert (await _embedder().embed("hi", EmbeddingPurpose.DOCUMENT)).vector == []


async def test_embed_reports_provider_billed_tokens(litellm_api):
    litellm_api.return_value = _response([[0.1]], prompt_tokens=42)

    result = await _embedder().embed("hi", EmbeddingPurpose.DOCUMENT)

    assert result.tokens == 42


async def test_embed_falls_back_to_local_count_when_provider_reports_no_usage(litellm_api):
    with patch.object(
        litellm_embedder, "count_tokens_batch", AsyncMock(return_value=[7])
    ) as count:
        result = await _embedder().embed("a\nb", EmbeddingPurpose.DOCUMENT)

    assert result.tokens == 7
    count.assert_awaited_once_with("openai/m", ["a b"])


async def test_provider_failure_raises_embedding_error(litellm_api):
    litellm_api.side_effect = RuntimeError("boom")

    with pytest.raises(EmbeddingError):
        await _embedder().embed("hi", EmbeddingPurpose.DOCUMENT)


def _rate_limit_error() -> litellm_embedder.litellm.RateLimitError:
    return litellm_embedder.litellm.RateLimitError(
        message="429 Too Many Requests", llm_provider="openai", model="m"
    )


@pytest.fixture
def instant_backoff(monkeypatch):
    """Skip every retry wait and record it, so a retry test takes no time.

    Our backoff waits on asyncio.sleep; the OpenAI SDK under litellm waits on anyio.sleep,
    so a hidden SDK retry is recorded too instead of really sleeping.
    """
    waits: list[float] = []

    async def no_wait(seconds, *args, **kwargs):
        waits.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", no_wait)
    monkeypatch.setattr(anyio, "sleep", no_wait)
    return waits


async def test_a_rate_limited_call_is_retried_and_returns_the_vector(
    litellm_api, instant_backoff
):
    litellm_api.side_effect = [_rate_limit_error(), _response([[0.4, 0.5]])]

    result = await _embedder().embed("hi", EmbeddingPurpose.DOCUMENT)

    assert result.vector == [0.4, 0.5]
    assert litellm_api.await_count == 2


def _gemini_rate_limit(retry_delay: str) -> dict:
    """Gemini's 429 body: no Retry-After header, the wait is Google's RetryInfo.retryDelay."""
    return {
        "error": {
            "code": 429,
            "message": "You exceeded your current quota, please check your plan and billing details.",
            "status": "RESOURCE_EXHAUSTED",
            "details": [
                {
                    "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                    "violations": [
                        {
                            "quotaMetric": "generativelanguage.googleapis.com/embed_content_requests",
                            "quotaId": "EmbedContentRequestsPerMinutePerProjectPerModel",
                        }
                    ],
                },
                {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": retry_delay},
            ],
        }
    }


@pytest.fixture
def provider_http(monkeypatch):
    """The provider's HTTP API, answering with the queued responses in order.

    litellm runs for real, so a 429 reaches the embedder as the `RateLimitError` litellm
    itself builds: the body only inside its message, the headers on
    `litellm_response_headers`. Queue answers on `.responses`, the last one repeating;
    `.requests` records the calls.
    """
    http = SimpleNamespace(responses=[], requests=[])

    async def send(client, request, *args, **kwargs):
        http.requests.append(request)
        answer = http.responses.pop(0) if len(http.responses) > 1 else http.responses[0]
        return httpx.Response(
            answer.status_code, headers=answer.headers, content=answer.content, request=request
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    return http


def _gemini_embedder():
    return _embedder("gemini", model="gemini/gemini-embedding-001")


async def test_gemini_retry_delay_is_waited_exactly_then_the_vector_is_returned(
    provider_http, instant_backoff, no_endpoint_overrides
):
    provider_http.responses += [
        httpx.Response(429, json=_gemini_rate_limit("23s")),
        httpx.Response(200, json={"embeddings": [{"values": [0.4, 0.5]}]}),
    ]

    with patch.object(litellm_embedder, "count_tokens_batch", AsyncMock(return_value=[1])):
        result = await _gemini_embedder().embed("hi", EmbeddingPurpose.DOCUMENT)

    assert result.vector == [0.4, 0.5]
    assert len(provider_http.requests) == 2
    assert instant_backoff == [23]


def _openai_embedder():
    """An OpenAI model; litellm sends it through the OpenAI SDK, which has retries of its own."""
    return _embedder(
        model="text-embedding-3-small", connection={"api_base": "http://openai-gateway/v1"}
    )


def _openai_rate_limit(retry_after: str) -> httpx.Response:
    return httpx.Response(
        429,
        json={"error": {"message": "Rate limit reached", "code": "rate_limit_exceeded"}},
        headers={"Retry-After": retry_after},
    )


@pytest.mark.parametrize(
    ("make_embedder", "rate_limited"),
    [
        (_gemini_embedder, httpx.Response(429, json=_gemini_rate_limit("64820s"))),
        (
            _gemini_embedder,
            httpx.Response(429, json={"error": {"code": 429}}, headers={"Retry-After": "3600"}),
        ),
        # 120s is over our 60s cap but within what the OpenAI SDK itself would wait.
        (_openai_embedder, _openai_rate_limit("120")),
    ],
    ids=[
        "gemini-retry-delay-of-18-hours",
        "gemini-retry-after-of-an-hour",
        "openai-retry-after-of-2-minutes",
    ],
)
async def test_a_provider_asking_to_wait_longer_than_the_cap_fails_at_once(
    provider_http, instant_backoff, no_endpoint_overrides, make_embedder, rate_limited
):
    provider_http.responses.append(rate_limited)

    with pytest.raises(Exception) as failure:
        await make_embedder().embed("hi", EmbeddingPurpose.DOCUMENT)

    assert str(getattr(failure.value, "code", None)) == "embedder_rate_limit"
    assert len(provider_http.requests) == 1
    assert instant_backoff == []


async def test_a_provider_that_stays_rate_limited_is_called_once_per_retry_then_fails(
    provider_http, instant_backoff, no_endpoint_overrides
):
    """7 retries of our own: 8 HTTP requests in all, none hidden inside the provider SDK."""
    provider_http.responses.append(_openai_rate_limit("1"))

    with pytest.raises(Exception) as failure:
        await _openai_embedder().embed("hi", EmbeddingPurpose.DOCUMENT)

    # By value: the user reads a rate-limit text, not the generic embedding failure.
    assert str(getattr(failure.value, "code", None)) == "embedder_rate_limit"
    assert len(provider_http.requests) == 8
    assert instant_backoff == [1, 1, 1, 1, 1, 1, 1]


@pytest.mark.parametrize("provider", ["openai", "cohere"])
async def test_deployment_base_url_reaches_every_provider(litellm_api, monkeypatch, provider):
    monkeypatch.setattr(litellm_embedder.settings, "CUSTOM_EMBED_BASE_URL", ENV_URL)

    await _embedder(provider).embed("hi", EmbeddingPurpose.DOCUMENT)

    request = litellm_api.await_args.kwargs
    assert request["api_base"] == ENV_URL
    assert "extra_headers" not in request


ENV_URL = "http://env-gateway:8080/v1"


async def test_config_headers_are_sent(litellm_api, no_endpoint_overrides):
    await _embedder(extra_headers={"X-Config": "from-config"}).embed(
        "hi", EmbeddingPurpose.DOCUMENT
    )

    assert litellm_api.await_args.kwargs["extra_headers"] == {"X-Config": "from-config"}


async def test_config_base_url_wins_over_env_base_url(litellm_api, monkeypatch):
    monkeypatch.setattr(litellm_embedder.settings, "CUSTOM_EMBED_BASE_URL", ENV_URL)

    await _embedder(connection={"api_base": "http://config-gateway:9090/v1"}).embed(
        "hi", EmbeddingPurpose.DOCUMENT
    )

    assert litellm_api.await_args.kwargs["api_base"] == "http://config-gateway:9090/v1"


@pytest.mark.parametrize("connection", [{}, {"api_base": ""}], ids=["unset", "empty"])
async def test_env_base_url_used_when_config_has_none(litellm_api, monkeypatch, connection):
    monkeypatch.setattr(litellm_embedder.settings, "CUSTOM_EMBED_BASE_URL", ENV_URL)

    await _embedder(connection=connection).embed("hi", EmbeddingPurpose.DOCUMENT)

    assert litellm_api.await_args.kwargs["api_base"] == ENV_URL


async def test_config_base_url_sent_without_env_settings(litellm_api, no_endpoint_overrides):
    await _embedder(connection={"api_base": "http://config-gateway:9090/v1"}).embed(
        "hi", EmbeddingPurpose.DOCUMENT
    )

    assert litellm_api.await_args.kwargs["api_base"] == "http://config-gateway:9090/v1"
    assert "extra_headers" not in litellm_api.await_args.kwargs


async def test_cohere_embedder_keeps_input_type_with_config_overrides(
    litellm_api, no_endpoint_overrides
):
    await _embedder(
        "cohere",
        connection={"api_base": "http://cohere-gateway/v1"},
        extra_headers={"X-Config": "c"},
    ).embed("hi", EmbeddingPurpose.DOCUMENT)

    request = litellm_api.await_args.kwargs
    assert request["api_base"] == "http://cohere-gateway/v1"
    assert request["extra_headers"] == {"X-Config": "c"}
    assert request["input_type"] == "search_document"


async def test_connection_and_parameters_reach_the_litellm_call(litellm_api, no_endpoint_overrides):
    """The request's connection arrives under LiteLLM argument names; its settings go out
    without the unset ones, task_type as Gemini's uppercase enum value."""
    await _embedder(
        "gemini",
        model="gemini/gemini-embedding-001",
        connection={"api_base": "http://gemini-gateway/v1"},
        parameters={"dimensions": 768, "task_type": "retrieval_document", "encoding_format": None},
    ).embed("hi", EmbeddingPurpose.DOCUMENT)

    assert litellm_api.await_args.kwargs == {
        "input": ["hi"],
        "api_key": "sk-test",
        "model": "gemini/gemini-embedding-001",
        "custom_llm_provider": "gemini",
        "api_base": "http://gemini-gateway/v1",
        "dimensions": 768,
        "task_type": "RETRIEVAL_DOCUMENT",
    }


async def test_azure_deployment_in_the_connection_is_never_sent(litellm_api, no_endpoint_overrides):
    """litellm sends any call carrying deployment_id to Azure."""
    await _embedder(connection={"api_base": "http://gw/v1", "deployment_id": "dep"}).embed(
        "hi", EmbeddingPurpose.DOCUMENT
    )

    assert "deployment_id" not in litellm_api.await_args.kwargs


def test_a_logged_config_never_shows_its_connection_or_headers():
    config = make_config("openai").model_copy(
        update={
            "connection": {"api_base": "http://user:pa55@gw/v1"},
            "extra_headers": {"X-Key": "header-secret"},
        }
    )

    for rendered in (repr(config), str(config), f"{config}"):
        assert "pa55" not in rendered
        assert "header-secret" not in rendered


async def test_any_provider_is_accepted(litellm_api, no_endpoint_overrides):
    await _embedder("voyage", model="voyage/voyage-3").embed("hi", EmbeddingPurpose.DOCUMENT)

    request = litellm_api.await_args.kwargs
    assert request["model"] == "voyage/voyage-3"
    assert request["custom_llm_provider"] == "voyage"


async def test_a_namespaced_model_on_a_self_hosted_openai_server_is_called_as_openai(
    litellm_api, no_endpoint_overrides
):
    await _embedder(
        model="BAAI/bge-m3", connection={"api_base": "http://embeddings.internal/v1"}
    ).embed("hi", EmbeddingPurpose.DOCUMENT)

    request = litellm_api.await_args.kwargs
    assert request["model"] == "openai/BAAI/bge-m3"
    assert request["custom_llm_provider"] == "openai"
    assert request["api_base"] == "http://embeddings.internal/v1"


async def test_azure_calls_its_deployment(litellm_api, no_endpoint_overrides):
    await _embedder(
        "azure",
        model="azure/ada",
        connection={"api_base": "https://x.openai.azure.com", "deployment_id": "my-deploy"},
    ).embed("hi", EmbeddingPurpose.DOCUMENT)

    request = litellm_api.await_args.kwargs
    assert request["model"] == "azure/my-deploy"
    assert request["custom_llm_provider"] == "azure"
    assert "deployment_id" not in request


async def test_an_aliased_provider_row_runs_as_its_litellm_provider(
    litellm_api, no_endpoint_overrides
):
    await _embedder("google_ai", model="gemini/gemini-embedding-001").embed(
        "hi", EmbeddingPurpose.DOCUMENT
    )

    request = litellm_api.await_args.kwargs
    assert request["model"] == "gemini/gemini-embedding-001"
    assert request["custom_llm_provider"] == "gemini"


async def test_bedrock_connection_arguments_reach_the_call(litellm_api, no_endpoint_overrides):
    connection = {
        "aws_access_key_id": "id",
        "aws_secret_access_key": "key",
        "aws_region_name": "eu-west-1",
    }

    await _embedder("bedrock", model="amazon.titan-embed-text-v2:0", connection=connection).embed(
        "hi", EmbeddingPurpose.DOCUMENT
    )

    request = litellm_api.await_args.kwargs
    assert request["model"] == "bedrock/amazon.titan-embed-text-v2:0"
    assert {name: request[name] for name in connection} == connection


async def test_an_unroutable_provider_fails_without_leaking_access(no_endpoint_overrides):
    # Real litellm, no mock: it refuses the provider before any network call.
    embedder = _embedder("no_such_provider", connection={"api_base": "https://secret.example"})

    with pytest.raises(EmbeddingError) as failure:
        await embedder.embed("hi", EmbeddingPurpose.DOCUMENT)

    assert str(failure.value) == (
        "LiteLLMEmbedder failed to embed text with no_such_provider model 'm'."
    )
    assert "sk-test" not in str(failure.value)
    assert "secret.example" not in str(failure.value)


async def test_a_main_secret_argument_other_than_api_key_carries_the_secret(
    litellm_api, no_endpoint_overrides
):
    await _embedder(
        "oci", model="oci/cohere.embed-english-v3.0", main_secret_argument="oci_key"
    ).embed("hi", EmbeddingPurpose.DOCUMENT)

    request = litellm_api.await_args.kwargs
    assert request["oci_key"] == "sk-test"
    assert "api_key" not in request
