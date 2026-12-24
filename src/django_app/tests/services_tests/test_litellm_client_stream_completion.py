"""Stream tests for LiteLLMClient.stream_completion.

`litellm.acompletion` is the LLM provider boundary and is replaced by a stub that
returns SimpleNamespace chunks; the client's own chunk handling runs for real.
"""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import litellm
import pytest
from litellm.litellm_core_utils.streaming_handler import CustomStreamWrapper
from litellm.llms.groq.chat.transformation import GroqChatCompletionStreamingHandler
from litellm.types.utils import PromptTokensDetailsWrapper, Usage

from src.shared.models import LLMConfigData
from tables.services.llm_clients.base import DoneEvent, LLMProviderError, TokenEvent
from tables.services.llm_clients.litellm_client import LiteLLMClient


def make_client(**config_fields) -> LiteLLMClient:
    return LiteLLMClient(
        LLMConfigData(model="gpt-4o", **config_fields), provider_name="openai", api_key=None
    )


def make_chunk(content: str | None = None, finish_reason: str | None = None):
    delta = SimpleNamespace(content=content, tool_calls=None)
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta, finish_reason=finish_reason)])


def make_acompletion_stub(chunks: list, received_kwargs: dict | None = None):
    async def chunk_stream():
        for chunk in chunks:
            yield chunk

    async def acompletion_stub(**kwargs):
        if received_kwargs is not None:
            received_kwargs.update(kwargs)
        return chunk_stream()

    return acompletion_stub


async def collect_events(
    chunks: list, client: LiteLLMClient | None = None, received_kwargs: dict | None = None
) -> list:
    client = client or make_client()
    with patch(
        "tables.services.llm_clients.litellm_client.litellm.acompletion",
        new=make_acompletion_stub(chunks, received_kwargs),
    ):
        return [event async for event in client.stream_completion([], [])]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("chunks", "expected_finish_reason"),
    [
        ([make_chunk(content="Hel"), make_chunk(content="lo"), make_chunk(finish_reason="length")], "length"),
        ([make_chunk(content="Hel"), make_chunk(content="lo", finish_reason="stop")], "stop"),
        # A later chunk without a finish reason does not erase the one already seen.
        ([make_chunk(content="Hel", finish_reason="length"), make_chunk(content="lo")], "length"),
        ([make_chunk(content="Hel"), make_chunk(content="lo")], None),
    ],
    ids=["length", "stop", "keeps-last-non-empty", "provider-reports-none"],
)
async def test_tokens_stream_and_the_finish_reason_reaches_the_done_event(chunks, expected_finish_reason):
    events = await collect_events(chunks)

    assert [event.content for event in events if isinstance(event, TokenEvent)] == ["Hel", "lo"]
    assert events[-1] == DoneEvent(finish_reason=expected_finish_reason)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("cache_write_details", "expected_cache_write"),
    [({}, 0), ({"cache_creation_tokens": 60}, 60)],
    ids=["provider-reports-no-cache-writes", "provider-reports-cache-writes"],
)
async def test_prompt_token_details_reach_the_done_event_usage(cache_write_details, expected_cache_write):
    # Real litellm objects: the details object drops the attributes a provider did not send.
    usage_chunk = SimpleNamespace(
        choices=[],
        usage=Usage(
            prompt_tokens=100,
            completion_tokens=20,
            total_tokens=120,
            prompt_tokens_details=PromptTokensDetailsWrapper(cached_tokens=40, **cache_write_details),
        ),
    )

    events = await collect_events([make_chunk(content="ok", finish_reason="stop"), usage_chunk])

    assert isinstance(events[-1], DoneEvent)
    usage = events[-1].usage
    assert (usage.prompt_tokens, usage.completion_tokens) == (100, 20)
    assert usage.cached_prompt_tokens == 40
    assert usage.cache_write_prompt_tokens == expected_cache_write


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("config_timeout", "sent_timeout"),
    [(None, 600), (30, 30), (600, 600)],
    ids=["unset-gets-the-maximum", "set-is-kept", "maximum-is-kept"],
)
async def test_every_call_reaches_litellm_with_a_timeout(config_timeout, sent_timeout):
    received_kwargs: dict = {}
    client = make_client(timeout=config_timeout)

    await collect_events([make_chunk(content="ok", finish_reason="stop")], client, received_kwargs)

    assert received_kwargs["timeout"] == sent_timeout


GROQ_MESSAGE = (
    "Tool call validation failed: attempted to call tool 'json' which was not in request.tools"
)

GROQ_TOOL_USE_FAILED_CHUNK = {
    "error": {
        "message": GROQ_MESSAGE,
        "type": "invalid_request_error",
        "code": "tool_use_failed",
        "failed_generation": "{}",
    }
}

GROQ_CONTENT_CHUNK = {
    "id": "chatcmpl-1",
    "object": "chat.completion.chunk",
    "created": 1,
    "model": "openai/gpt-oss-120b",
    "choices": [{"index": 0, "delta": {"content": "Hel"}, "finish_reason": None}],
}


def litellm_stream_over(raw_groq_chunks: list[dict]) -> CustomStreamWrapper:
    """Build the stream litellm itself hands out for a Groq response.

    litellm's own Groq handler and CustomStreamWrapper run for real, so the exception that
    comes out of iterating is the one litellm produces. Only the raw HTTP body (the fake
    chunks) and the logging object, which litellm needs only for its callbacks, are
    stand-ins.
    """

    async def raw_http_stream():
        for chunk in raw_groq_chunks:
            yield "data: " + json.dumps(chunk)

    logging_obj = MagicMock(model_call_details={})
    logging_obj.dispatch_failure_handlers = AsyncMock()
    logging_obj.async_failure_handler = AsyncMock()
    return CustomStreamWrapper(
        completion_stream=GroqChatCompletionStreamingHandler(
            streaming_response=raw_http_stream(), sync_stream=False
        ),
        model="openai/gpt-oss-120b",
        custom_llm_provider="groq",
        logging_obj=logging_obj,
    )


def make_groq_client() -> LiteLLMClient:
    return LiteLLMClient(
        LLMConfigData(model="openai/gpt-oss-120b"), provider_name="groq", api_key=None
    )


async def stream_events_from(response) -> list:
    async def acompletion_stub(**kwargs):
        return response

    with patch(
        "tables.services.llm_clients.litellm_client.litellm.acompletion", new=acompletion_stub
    ):
        return [event async for event in make_groq_client().stream_completion([], [])]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "raw_groq_chunks",
    [
        [GROQ_TOOL_USE_FAILED_CHUNK],
        [GROQ_CONTENT_CHUNK, GROQ_TOOL_USE_FAILED_CHUNK],
    ],
    ids=["before_first_chunk", "after_first_chunk"],
)
async def test_groq_error_chunk_surfaces_as_provider_error(raw_groq_chunks):
    with pytest.raises(LLMProviderError) as excinfo:
        await stream_events_from(litellm_stream_over(raw_groq_chunks))

    assert excinfo.value.code == "tool_use_failed"
    assert excinfo.value.provider == "groq"
    assert excinfo.value.message == GROQ_MESSAGE


@pytest.mark.asyncio
async def test_error_without_provider_body_is_reraised_unchanged():
    async def failing_stream():
        raise RuntimeError("connection reset")
        yield  # pragma: no cover

    with pytest.raises(RuntimeError, match="connection reset"):
        await stream_events_from(failing_stream())


@pytest.mark.asyncio
async def test_cyclic_exception_chain_without_provider_body_is_reraised():
    async def failing_stream():
        first = RuntimeError("first")
        second = RuntimeError("second")
        first.__context__ = second
        second.__context__ = first
        raise first
        yield  # pragma: no cover

    with pytest.raises(RuntimeError, match="first"):
        await stream_events_from(failing_stream())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("body", "expected_code", "expected_message"),
    [
        ({"error": {"message": "rate limited", "code": "rate_limit_exceeded"}}, "rate_limit_exceeded", "rate limited"),
        # A multi-line provider message must not forge log lines.
        ({"message": "rate limited\nFAKE LOG LINE", "code": "rate_limit_exceeded"}, "rate_limit_exceeded", "rate limited FAKE LOG LINE"),
    ],
    ids=["error-envelope", "flattened-to-one-line"],
)
async def test_provider_error_body_surfaces_as_provider_error(body, expected_code, expected_message):
    class ProviderRejected(Exception):
        pass

    error = ProviderRejected()
    error.body = body

    async def failing_stream():
        raise error
        yield  # pragma: no cover

    with pytest.raises(LLMProviderError) as excinfo:
        await stream_events_from(failing_stream())

    assert (excinfo.value.code, excinfo.value.message) == (expected_code, expected_message)


@pytest.mark.asyncio
async def test_original_exception_wins_over_context():
    class ProviderRejected(Exception):
        def __init__(self, message):
            super().__init__(message)
            self.body = {"message": message, "code": "a"}

    async def failing_stream():
        try:
            raise ProviderRejected("from context")
        except ProviderRejected:
            error = ValueError("wrapper")
            error.original_exception = ProviderRejected("from original")
            raise error
        yield  # pragma: no cover

    with pytest.raises(LLMProviderError) as excinfo:
        await stream_events_from(failing_stream())

    assert excinfo.value.message == "from original"


@pytest.mark.asyncio
async def test_config_timeout_surfaces_as_a_builtin_timeout_naming_the_provider():
    # Callers (CDT explain's "every batch timed out" check) catch the builtin
    # TimeoutError; litellm.Timeout is not one.
    async def acompletion_timing_out(**kwargs):
        raise litellm.Timeout(
            message="Request timed out.", model=kwargs["model"], llm_provider="openai"
        )

    with (
        patch(
            "tables.services.llm_clients.litellm_client.litellm.acompletion",
            new=acompletion_timing_out,
        ),
        pytest.raises(TimeoutError) as excinfo,
    ):
        [event async for event in make_client().stream_completion([], [])]

    assert excinfo.value.provider == "openai"


class EndlessProviderStream:
    """Sends a chunk every 20 ms forever: always well within any per-read timeout."""

    def __init__(self):
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        await asyncio.sleep(0.02)
        return make_chunk(content="token")

    async def aclose(self):
        self.closed = True


@pytest.mark.asyncio
async def test_a_provider_that_keeps_sending_is_cut_off_at_the_call_time_limit():
    provider_stream = EndlessProviderStream()

    async def acompletion_stub(**kwargs):
        return provider_stream

    stream = make_client().stream_completion([], [], time_limit_seconds=0.2)
    loop = asyncio.get_running_loop()
    started_at = loop.time()
    with (
        patch(
            "tables.services.llm_clients.litellm_client.litellm.acompletion",
            new=acompletion_stub,
        ),
        pytest.raises(TimeoutError) as excinfo,
    ):
        # Fetch each event in a task of its own, as SSEMixin does; the outer bound makes
        # a limit that never fires fail the test (by the elapsed check) instead of hanging it.
        async with asyncio.timeout(5):
            while True:
                await asyncio.ensure_future(anext(stream))

    assert loop.time() - started_at < 1
    assert excinfo.value.provider == "openai"
    assert provider_stream.closed


@pytest.mark.asyncio
async def test_a_read_timeout_mid_stream_surfaces_as_a_builtin_timeout():
    # Past the response headers litellm reports the read timeout wrapped in a
    # MidStreamFallbackError, not as litellm.Timeout.
    async def stream_timing_out():
        raise httpx.ReadTimeout("Read timed out", request=httpx.Request("POST", "http://llm"))
        yield

    logging_obj = MagicMock(model_call_details={})
    logging_obj.dispatch_failure_handlers = AsyncMock()
    logging_obj.async_failure_handler = AsyncMock()

    async def acompletion_stub(**kwargs):
        return CustomStreamWrapper(
            completion_stream=stream_timing_out(),
            model="gpt-4o",
            custom_llm_provider="openai",
            logging_obj=logging_obj,
        )

    with (
        patch(
            "tables.services.llm_clients.litellm_client.litellm.acompletion",
            new=acompletion_stub,
        ),
        pytest.raises(TimeoutError) as excinfo,
    ):
        [event async for event in make_client().stream_completion([], [])]

    assert excinfo.value.provider == "openai"
