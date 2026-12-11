"""
Tests for RedisStreamToolEventEmitter.

Verifies live agent.tool_call / agent.tool_result envelopes, name resolution,
truncation, token usage accumulation, and that live-publish failures never
propagate.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import litellm
import pytest
from app.emitters import redis_tool_events
from app.emitters.redis_tool_events import RedisStreamToolEventEmitter
from app.llm.client import LLMChunk
from shared.knowledge.target import KnowledgeSearchTarget
from app.loop.result import LoopResult
from shared.models.agent_service import TokenUsage, ToolResult
from shared.models.ai_providers import LLMConfigData, LLMData
from shared.models.knowledge import NaiveRagSearchConfig
from shared.models.knowledge_new import FoundChunk, SearchUsage

from tests.log_capture import assert_masked_exception, capture_logs_at, log_line_starting_with

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_emitter() -> tuple[RedisStreamToolEventEmitter, list[dict]]:
    """Return (emitter, published_calls) where published_calls accumulates
    every dict passed to client.publish."""
    published: list[dict] = []

    client = MagicMock()

    async def capture_publish(
        stream: str,
        fields: dict,
        maxlen: int | None = 1_000_000,
        approximate: bool = True,
        ttl_s: int | None = None,
    ) -> None:
        published.append(fields)

    client.publish = capture_publish

    emitter = RedisStreamToolEventEmitter(
        client=client,
        result_stream_prefix="agent.results",
        correlation_id="test-corr",
        result_stream_ttl_s=3600,
    )
    return emitter, published


def _make_recording_client() -> tuple[MagicMock, list[dict]]:
    """Return (client, publish_calls) where publish_calls records the stream,
    maxlen and ttl_s of every client.publish call."""
    publish_calls: list[dict] = []
    client = MagicMock()

    async def record_publish(
        stream: str,
        fields: dict,
        maxlen: int | None = 1_000_000,
        approximate: bool = True,
        ttl_s: int | None = None,
    ) -> None:
        publish_calls.append(
            {"stream": stream, "fields": fields, "maxlen": maxlen, "ttl_s": ttl_s}
        )

    client.publish = record_publish
    return client, publish_calls


def _decode_payload(fields: dict) -> dict:
    return json.loads(fields["payload"])


def _make_loop_result() -> LoopResult:
    return LoopResult(
        final_text="done",
        tool_invocations=1,
        iterations=1,
        stop_reason="completed",
        token_usage=TokenUsage(),
    )


def _make_knowledge_target() -> KnowledgeSearchTarget:
    return KnowledgeSearchTarget(
        collection_id=10,
        rag_id=2,
        rag_type="naive",
        search_config=NaiveRagSearchConfig(),
    )


# ---------------------------------------------------------------------------
# Live tool_call envelope
# ---------------------------------------------------------------------------


async def test_on_tool_call_publishes_live_envelope():
    emitter, published = _make_emitter()
    await emitter.on_tool_call({"id": "call_1", "name": "search", "arguments": '{"q": "x"}'})

    assert len(published) == 1
    assert published[0]["type"] == "agent.tool_call"
    assert published[0]["correlation_id"] == "test-corr"
    payload = _decode_payload(published[0])
    assert payload["id"] == "call_1"
    assert payload["name"] == "search"
    assert payload["arguments"] == '{"q": "x"}'
    assert payload["truncated"] is False
    assert payload["token_usage"] == {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "cached_prompt_tokens": 0,
        "cache_write_prompt_tokens": 0,
        "total_cost_usd": 0.0,
    }
    assert payload["task"] is None


async def test_on_task_start_publishes_live_envelope():
    emitter, published = _make_emitter()
    await emitter.on_task_start("task_a", 0)

    assert len(published) == 1
    assert published[0]["type"] == "agent.task_start"
    payload = _decode_payload(published[0])
    assert payload["task"] == {"name": "task_a", "order": 0}


async def test_on_task_start_labels_subsequent_live_tool_events():
    emitter, published = _make_emitter()
    await emitter.on_task_start("task_a", 0)
    await emitter.on_tool_call({"id": "call_1", "name": "search", "arguments": "{}"})
    await emitter.on_tool_result(
        ToolResult(tool_call_id="call_1", content="result", is_error=False)
    )

    call_payload = _decode_payload(published[1])
    result_payload = _decode_payload(published[2])
    assert call_payload["task"] == {"name": "task_a", "order": 0}
    assert result_payload["task"] == {"name": "task_a", "order": 0}


# ---------------------------------------------------------------------------
# Live tool_result envelope
# ---------------------------------------------------------------------------


async def test_on_tool_result_resolves_name_from_prior_call():
    emitter, published = _make_emitter()
    await emitter.on_tool_call({"id": "call_1", "name": "search", "arguments": "{}"})
    await emitter.on_tool_result(
        ToolResult(tool_call_id="call_1", content="result text", is_error=False)
    )

    result_envelope = published[1]
    assert result_envelope["type"] == "agent.tool_result"
    payload = _decode_payload(result_envelope)
    assert payload["tool_call_id"] == "call_1"
    assert payload["name"] == "search"
    assert payload["content"] == "result text"
    assert payload["is_error"] is False
    assert payload["truncated"] is False


async def test_on_tool_result_without_prior_call_has_null_name_and_duration():
    emitter, published = _make_emitter()
    await emitter.on_tool_result(
        ToolResult(tool_call_id="unknown_call", content="x", is_error=False)
    )

    payload = _decode_payload(published[0])
    assert payload["name"] is None
    assert payload["duration_ms"] is None


# ---------------------------------------------------------------------------
# Sensitive tool-call arguments
# ---------------------------------------------------------------------------


async def _published_arguments(arguments: str) -> str:
    emitter, published = _make_emitter()
    await emitter.on_tool_call({"id": "call_1", "name": "fetch", "arguments": arguments})
    return _decode_payload(published[0])["arguments"]


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        pytest.param(
            '{"query": "weather", "api_key": "sk-live-1"}',
            {"query": "weather", "api_key": "***"},
            id="sensitive-key-masked-plain-key-kept",
        ),
        pytest.param(
            '{"connection": {"password": "hunter2", "user": "bob"}, "items": [{"token": "t-1"}]}',
            {"connection": {"password": "***", "user": "bob"}, "items": [{"token": "***"}]},
            id="nested",
        ),
        pytest.param('[{"secret": "s-1", "id": 3}]', [{"secret": "***", "id": 3}], id="top-level-array"),
    ],
)
async def test_tool_call_arguments_reach_the_session_with_sensitive_values_masked(arguments, expected):
    assert json.loads(await _published_arguments(arguments)) == expected


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        pytest.param('{"apikey":"x123"}', {"apikey": "***"}, id="compact"),
        pytest.param('{"api_key": "sk-live-abc", "q": 1}', {"api_key": "***", "q": 1}, id="plain-key-kept"),
        pytest.param(
            '{"credentials": {"user": "u", "pin": "4321"}}',
            {"credentials": "***"},
            id="object-under-a-sensitive-key",
        ),
    ],
)
async def test_json_inside_a_string_value_is_masked_by_key(body, expected):
    published = json.loads(await _published_arguments(json.dumps({"body": body})))

    assert json.loads(published["body"]) == expected


async def test_non_ascii_arguments_stay_readable():
    assert await _published_arguments('{"city": "Kraków"}') == '{"city": "Kraków"}'


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        pytest.param(
            "api_key=sk-live-1", "<hidden: not a JSON object or array, 17 characters>", id="not-json"
        ),
        pytest.param(
            '"sk-live-1"', "<hidden: not a JSON object or array, 11 characters>", id="json-scalar"
        ),
        pytest.param(
            "[" * 100_000 + "]" * 100_000,
            "<hidden: could not be masked, 200000 characters>",
            id="too-deeply-nested",
        ),
        pytest.param("", "", id="empty-has-nothing-to-hide"),
    ],
)
async def test_arguments_that_cannot_be_masked_are_hidden(arguments, expected):
    assert await _published_arguments(arguments) == expected


# ---------------------------------------------------------------------------
# Secrets the run opened, masked by value
# ---------------------------------------------------------------------------

# Holds an `&`, where the name rules (`api_key=…`) stop.
_OPENED = "opened&value-42"


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        pytest.param({"note": _OPENED}, {"note": "[REDACTED]"}, id="harmless-key"),
        pytest.param(
            {"items": [{"text": f"use {_OPENED} here"}], "page": 2},
            {"items": [{"text": "use [REDACTED] here"}], "page": 2},
            id="nested",
        ),
        pytest.param(
            {"body": json.dumps({"key": _OPENED})},
            {"body": '{"key": "[REDACTED]"}'},
            id="json-inside-a-string",
        ),
        pytest.param(
            {"url": f"https://example.com/data?api_key={_OPENED}"},
            {"url": "https://example.com/data?api_key=***"},
            id="before-the-name-rules",
        ),
    ],
)
async def test_a_secret_the_run_opened_is_masked_in_tool_call_arguments(arguments, expected):
    emitter, published = _make_emitter()
    emitter.register_secret(_OPENED)

    await emitter.on_tool_call(
        {"id": "call_1", "name": "fetch", "arguments": json.dumps(arguments)}
    )

    assert json.loads(_decode_payload(published[0])["arguments"]) == expected


def _loop_result(final_text: str) -> LoopResult:
    return LoopResult(
        final_text=final_text,
        tool_invocations=0,
        iterations=1,
        stop_reason="completed",
        token_usage=TokenUsage(),
    )


@pytest.mark.parametrize(
    ("publish", "field"),
    [
        pytest.param(
            lambda emitter, text: emitter.on_tool_result(
                ToolResult(tool_call_id="call_1", content=text, is_error=False)
            ),
            "content",
            id="tool-result-content",
        ),
        pytest.param(
            lambda emitter, text: emitter.on_task_finish("task_a", 0, _loop_result(text)),
            "message",
            id="task-finish-message",
        ),
    ],
)
async def test_a_secret_the_run_opened_is_masked_before_the_text_is_truncated(publish, field):
    emitter, published = _make_emitter()
    emitter.register_secret(_OPENED)

    # The value straddles the 2000-character limit: masked first, no prefix of it is left.
    await publish(emitter, "y" * 1995 + _OPENED)

    assert _decode_payload(published[0])[field] == "y" * 1995 + "[REDA"


async def test_a_secret_the_run_opened_is_masked_in_the_knowledge_query_before_name_rules():
    emitter, published = _make_emitter()
    emitter.register_secret(_OPENED)

    # The name rule alone stops at the `&` and would leave the rest of the value.
    await emitter.on_knowledge_search(_make_knowledge_target(), f"docs for api_key={_OPENED}", [])

    assert _decode_payload(published[0])["knowledge_query"] == "docs for api_key=***"


@pytest.mark.parametrize(
    ("result", "error", "field", "expected"),
    [
        pytest.param(
            [FoundChunk(order=0, similarity=0.9, text=f"the key is {_OPENED}")],
            None,
            "chunks",
            [{"order": 0, "similarity": 0.9, "text": "the key is [REDACTED]", "source": "", "document_id": None}],
            id="chunk-text",
        ),
        pytest.param(f"answer: {_OPENED}", None, "answer", "answer: [REDACTED]", id="graph-answer"),
        pytest.param([], f"failed with {_OPENED}", "error", "failed with [REDACTED]", id="error"),
    ],
)
async def test_a_secret_the_run_opened_is_masked_in_the_knowledge_search_result(
    result, error, field, expected
):
    emitter, published = _make_emitter()
    emitter.register_secret(_OPENED)

    await emitter.on_knowledge_search(_make_knowledge_target(), "q", result, error=error)

    assert _decode_payload(published[0])[field] == expected


async def test_a_secret_the_run_opened_is_masked_in_the_agent_error():
    emitter, published = _make_emitter()
    emitter.register_secret(_OPENED)

    await emitter.on_error(RuntimeError(f"provider rejected key {_OPENED}"))

    assert published[0]["type"] == "agent.error"
    # The exception's text never reaches the session; the secret is in no part of it.
    assert _decode_payload(published[0])["error"]["code"] == "agent_failed"
    assert _OPENED not in json.dumps(_decode_payload(published[0]))


async def test_the_final_result_is_flow_data_and_keeps_what_the_agent_wrote():
    emitter, published = _make_emitter()
    emitter.register_secret(_OPENED)

    await emitter.on_final(_loop_result(f"the key is {_OPENED}"))

    assert published[0]["type"] == "agent.result"
    assert _decode_payload(published[0])["final_text"] == f"the key is {_OPENED}"


async def test_a_secret_the_run_opened_is_masked_in_a_held_back_knowledge_call():
    emitter, published = _make_emitter()
    emitter.register_knowledge_tool("search_docs_naive")
    emitter.register_secret(_OPENED)

    await emitter.on_tool_call(
        {"id": "call_1", "name": "search_docs_naive", "arguments": json.dumps({"query": _OPENED})}
    )
    await emitter.on_tool_result(
        ToolResult(tool_call_id="call_1", content="Tool timed out", is_error=True)
    )

    assert json.loads(_decode_payload(published[0])["arguments"]) == {"query": "[REDACTED]"}


async def test_long_arguments_are_masked_before_they_are_truncated():
    emitter, published = _make_emitter()
    arguments = json.dumps({"api_key": "sk-live-1", "text": "x" * 3000})

    await emitter.on_tool_call({"id": "call_1", "name": "fetch", "arguments": arguments})

    payload = _decode_payload(published[0])
    assert payload["arguments"].startswith('{"api_key": "***", "text": "xxx')
    assert payload["truncated"] is True
    assert "sk-live-1" not in published[0]["payload"]


# ---------------------------------------------------------------------------
# Truncation
# ---------------------------------------------------------------------------


async def test_on_tool_call_truncates_long_arguments():
    emitter, published = _make_emitter()
    long_arguments = json.dumps({"text": "x" * 3000})
    await emitter.on_tool_call({"id": "call_1", "name": "search", "arguments": long_arguments})

    payload = _decode_payload(published[0])
    assert len(payload["arguments"]) == 2000
    assert payload["truncated"] is True


async def test_on_tool_result_truncates_long_content():
    emitter, published = _make_emitter()
    long_content = "y" * 3000
    await emitter.on_tool_result(
        ToolResult(tool_call_id="call_1", content=long_content, is_error=False)
    )

    payload = _decode_payload(published[0])
    assert len(payload["content"]) == 2000
    assert payload["truncated"] is True


# ---------------------------------------------------------------------------
# on_chunk publishes nothing live but accumulates usage
# ---------------------------------------------------------------------------


async def test_on_chunk_publishes_nothing_live():
    emitter, published = _make_emitter()
    await emitter.on_chunk(LLMChunk(delta_text="hello"))

    assert published == []


async def test_on_chunk_without_usage_leaves_totals_zero():
    emitter, published = _make_emitter()
    await emitter.on_chunk(LLMChunk(delta_text="hello"))
    await emitter.on_tool_call({"id": "call_1", "name": "search", "arguments": "{}"})

    payload = _decode_payload(published[0])
    assert payload["token_usage"] == {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "cached_prompt_tokens": 0,
        "cache_write_prompt_tokens": 0,
        "total_cost_usd": 0.0,
    }


async def test_token_usage_on_tool_call_is_delta_since_last_live_event():
    emitter, published = _make_emitter()
    await emitter.on_chunk(
        LLMChunk(usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15})
    )
    await emitter.on_tool_call({"id": "call_1", "name": "search", "arguments": "{}"})

    first_payload = _decode_payload(published[0])
    assert first_payload["token_usage"] == {
        "prompt_tokens": 10,
        "completion_tokens": 5,
        "total_tokens": 15,
        "cached_prompt_tokens": 0,
        "cache_write_prompt_tokens": 0,
        "total_cost_usd": 0.0,
    }

    await emitter.on_chunk(
        LLMChunk(usage={"prompt_tokens": 20, "completion_tokens": 8, "total_tokens": 28})
    )
    await emitter.on_tool_call({"id": "call_2", "name": "search", "arguments": "{}"})

    second_payload = _decode_payload(published[1])
    assert second_payload["token_usage"] == {
        "prompt_tokens": 20,
        "completion_tokens": 8,
        "total_tokens": 28,
        "cached_prompt_tokens": 0,
        "cache_write_prompt_tokens": 0,
        "total_cost_usd": 0.0,
    }


async def test_token_usage_on_tool_call_includes_cached_prompt_tokens_delta():
    emitter, published = _make_emitter()
    await emitter.on_chunk(
        LLMChunk(
            usage={
                "prompt_tokens": 10,
                "completion_tokens": 5,
                "total_tokens": 15,
                "cached_prompt_tokens": 4,
                "total_cost_usd": 0.0,
            }
        )
    )
    await emitter.on_tool_call({"id": "call_1", "name": "search", "arguments": "{}"})

    first_payload = _decode_payload(published[0])
    assert first_payload["token_usage"] == {
        "prompt_tokens": 10,
        "completion_tokens": 5,
        "total_tokens": 15,
        "cached_prompt_tokens": 4,
        "cache_write_prompt_tokens": 0,
        "total_cost_usd": 0.0,
    }

    await emitter.on_chunk(
        LLMChunk(
            usage={
                "prompt_tokens": 20,
                "completion_tokens": 8,
                "total_tokens": 28,
                "cached_prompt_tokens": 6,
                "total_cost_usd": 0.0,
            }
        )
    )
    await emitter.on_tool_result(
        ToolResult(tool_call_id="call_1", content="result", is_error=False)
    )

    second_payload = _decode_payload(published[1])
    assert second_payload["token_usage"] == {
        "prompt_tokens": 20,
        "completion_tokens": 8,
        "total_tokens": 28,
        "cached_prompt_tokens": 6,
        "cache_write_prompt_tokens": 0,
        "total_cost_usd": 0.0,
    }


async def test_token_usage_on_tool_result_immediately_after_tool_call_is_zero():
    emitter, published = _make_emitter()
    await emitter.on_chunk(
        LLMChunk(usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15})
    )
    await emitter.on_tool_call({"id": "call_1", "name": "search", "arguments": "{}"})
    await emitter.on_tool_result(
        ToolResult(tool_call_id="call_1", content="result", is_error=False)
    )

    tool_call_payload = _decode_payload(published[0])
    assert tool_call_payload["token_usage"] == {
        "prompt_tokens": 10,
        "completion_tokens": 5,
        "total_tokens": 15,
        "cached_prompt_tokens": 0,
        "cache_write_prompt_tokens": 0,
        "total_cost_usd": 0.0,
    }

    tool_result_payload = _decode_payload(published[1])
    assert tool_result_payload["token_usage"] == {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "cached_prompt_tokens": 0,
        "cache_write_prompt_tokens": 0,
        "total_cost_usd": 0.0,
    }


async def test_token_usage_delta_excludes_tokens_lost_to_failed_publish():
    client = MagicMock()
    published: list[dict] = []
    call_count = {"n": 0}

    async def flaky_publish(stream: str, fields: dict, **options) -> None:
        call_count["n"] += 1
        if call_count["n"] == 1:
            raise RuntimeError("redis unavailable")

        published.append(fields)

    client.publish = flaky_publish

    emitter = RedisStreamToolEventEmitter(
        client=client,
        result_stream_prefix="agent.results",
        correlation_id="test-corr",
        result_stream_ttl_s=3600,
    )

    # First live envelope's publish fails; its token delta (round 1) is
    # dropped from the stream, but the snapshot still advances so round 1
    # tokens are never re-emitted on the next event.
    await emitter.on_chunk(
        LLMChunk(usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15})
    )
    await emitter.on_tool_call({"id": "call_1", "name": "search", "arguments": "{}"})

    await emitter.on_chunk(
        LLMChunk(usage={"prompt_tokens": 20, "completion_tokens": 8, "total_tokens": 28})
    )
    await emitter.on_tool_result(
        ToolResult(tool_call_id="call_1", content="result", is_error=False)
    )

    assert len(published) == 1
    tool_result_payload = _decode_payload(published[0])
    assert tool_result_payload["token_usage"] == {
        "prompt_tokens": 20,
        "completion_tokens": 8,
        "total_tokens": 28,
        "cached_prompt_tokens": 0,
        "cache_write_prompt_tokens": 0,
        "total_cost_usd": 0.0,
    }


async def test_token_usage_delta_carries_nonzero_cost_across_two_live_events():
    """total_cost_usd deltas accumulate the same way as token counts."""
    emitter, published = _make_emitter()
    await emitter.on_chunk(
        LLMChunk(
            usage={
                "prompt_tokens": 10,
                "completion_tokens": 5,
                "total_tokens": 15,
                "total_cost_usd": 0.001,
            }
        )
    )
    await emitter.on_tool_call({"id": "call_1", "name": "search", "arguments": "{}"})

    first_payload = _decode_payload(published[0])
    first_usage = first_payload["token_usage"]
    assert first_usage["total_cost_usd"] == pytest.approx(0.001)
    assert first_usage["prompt_tokens"] == 10
    assert first_usage["completion_tokens"] == 5
    assert first_usage["total_tokens"] == 15
    assert first_usage["cached_prompt_tokens"] == 0

    await emitter.on_chunk(
        LLMChunk(
            usage={
                "prompt_tokens": 20,
                "completion_tokens": 8,
                "total_tokens": 28,
                "total_cost_usd": 0.0025,
            }
        )
    )
    await emitter.on_tool_result(
        ToolResult(tool_call_id="call_1", content="result", is_error=False)
    )

    second_payload = _decode_payload(published[1])
    second_usage = second_payload["token_usage"]
    assert second_usage["total_cost_usd"] == pytest.approx(0.0025)
    assert second_usage["prompt_tokens"] == 20
    assert second_usage["completion_tokens"] == 8
    assert second_usage["total_tokens"] == 28
    assert second_usage["cached_prompt_tokens"] == 0


# ---------------------------------------------------------------------------
# on_task_finish
# ---------------------------------------------------------------------------


async def test_on_task_finish_publishes_full_payload_shape():
    emitter, published = _make_emitter()
    result = LoopResult(
        final_text="task result text",
        tool_invocations=1,
        iterations=2,
        stop_reason="completed",
        token_usage=TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
    )
    await emitter.on_task_finish("task_a", 0, result)

    assert len(published) == 1
    assert published[0]["type"] == "agent.task_finish"
    payload = _decode_payload(published[0])
    assert payload == {
        "task": {"name": "task_a", "order": 0},
        "message": "task result text",
        "truncated": False,
        "token_usage": {
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "total_tokens": 15,
            "cached_prompt_tokens": 0,
            "cache_write_prompt_tokens": 0,
            "total_cost_usd": 0.0,
        },
        "iterations": 2,
        "tool_invocations": 1,
        "stop_reason": "completed",
    }


async def test_on_task_finish_truncates_long_final_text():
    emitter, published = _make_emitter()
    long_text = "z" * 3000
    result = LoopResult(
        final_text=long_text,
        tool_invocations=0,
        iterations=1,
        stop_reason="completed",
        token_usage=TokenUsage(),
    )
    await emitter.on_task_finish("task_a", 0, result)

    payload = _decode_payload(published[0])
    assert len(payload["message"]) == 2000
    assert payload["truncated"] is True


async def test_on_task_finish_publish_failure_does_not_propagate():
    client = MagicMock()

    async def failing_publish(stream: str, fields: dict, **options) -> None:
        raise RuntimeError("redis unavailable")

    client.publish = failing_publish

    emitter = RedisStreamToolEventEmitter(
        client=client,
        result_stream_prefix="agent.results",
        correlation_id="test-corr",
        result_stream_ttl_s=3600,
    )

    await emitter.on_task_finish("task_a", 0, _make_loop_result())


async def test_tool_events_after_a_task_finished_carry_no_task():
    emitter, published = _make_emitter()
    await emitter.on_task_start("task_a", 0)
    await emitter.on_task_finish("task_a", 0, _make_loop_result())
    await emitter.on_tool_call({"id": "call_1", "name": "search", "arguments": "{}"})

    assert _decode_payload(published[-1])["task"] is None


async def test_on_task_finish_consumes_token_delta_at_task_boundary():
    emitter, published = _make_emitter()
    await emitter.on_chunk(
        LLMChunk(usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15})
    )
    result = LoopResult(
        final_text="task result",
        tool_invocations=0,
        iterations=1,
        stop_reason="completed",
        token_usage=TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
    )
    await emitter.on_task_finish("task_a", 0, result)

    await emitter.on_chunk(
        LLMChunk(usage={"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5})
    )
    await emitter.on_tool_call({"id": "call_1", "name": "search", "arguments": "{}"})

    tool_call_payload = _decode_payload(published[-1])
    assert tool_call_payload["token_usage"] == {
        "prompt_tokens": 3,
        "completion_tokens": 2,
        "total_tokens": 5,
        "cached_prompt_tokens": 0,
        "cache_write_prompt_tokens": 0,
        "total_cost_usd": 0.0,
    }


# ---------------------------------------------------------------------------
# Full sequence and terminal payload parity with batch
# ---------------------------------------------------------------------------


async def test_full_sequence_terminal_payload_unchanged_by_live_events():
    emitter, published = _make_emitter()
    await emitter.on_task_start("task_a", 0)
    await emitter.on_tool_call({"id": "call_1", "name": "search", "arguments": "{}"})
    await emitter.on_tool_result(
        ToolResult(tool_call_id="call_1", content="result", is_error=False)
    )
    await emitter.on_task_finish("task_a", 0, _make_loop_result())
    await emitter.on_final(_make_loop_result())

    assert [fields["type"] for fields in published] == [
        "agent.task_start",
        "agent.tool_call",
        "agent.tool_result",
        "agent.task_finish",
        "agent.result",
    ]
    final_payload = _decode_payload(published[-1])
    assert final_payload["final_text"] == "done"


# ---------------------------------------------------------------------------
# Live publish failures never propagate
# ---------------------------------------------------------------------------


async def test_live_publish_failure_does_not_propagate():
    client = MagicMock()
    published: list[dict] = []

    async def flaky_publish(stream: str, fields: dict, **options) -> None:
        if fields["type"] == "agent.tool_call":
            raise RuntimeError("redis unavailable")
        published.append(fields)

    client.publish = flaky_publish

    emitter = RedisStreamToolEventEmitter(
        client=client,
        result_stream_prefix="agent.results",
        correlation_id="test-corr",
        result_stream_ttl_s=3600,
    )

    # First publish (live tool_call) raises internally but must not propagate.
    await emitter.on_tool_call({"id": "call_1", "name": "search", "arguments": "{}"})
    await emitter.on_final(_make_loop_result())

    (final,) = published
    assert final["type"] == "agent.result"


# ---------------------------------------------------------------------------
# on_knowledge_search
# ---------------------------------------------------------------------------


async def test_on_knowledge_search_publishes_full_payload_shape():
    emitter, published = _make_emitter()
    chunks = [
        FoundChunk(
            order=0,
            similarity=0.9,
            text="EpicStaff is an agentic UI platform.",
            source="intro.pdf",
        )
    ]

    await emitter.on_knowledge_search(
        _make_knowledge_target(), "what is epicstaff", chunks, duration_ms=250
    )

    assert len(published) == 1
    assert published[0]["type"] == "agent.knowledge_search"
    payload = _decode_payload(published[0])
    assert payload == {
        "collection_id": 10,
        "rag_id": 2,
        "rag_type": "naive",
        "retrieved_chunks": 1,
        "knowledge_query": "what is epicstaff",
        "rag_search_config": NaiveRagSearchConfig().model_dump(),
        "chunks": [chunks[0].model_dump()],
        "answer": None,
        "token_usage": {},
        "duration_ms": 250,
    }


async def test_on_knowledge_search_graph_answer_shape():
    emitter, published = _make_emitter()

    await emitter.on_knowledge_search(_make_knowledge_target(), "why", "the synthesised answer")

    payload = _decode_payload(published[0])
    assert payload["chunks"] == []
    assert payload["retrieved_chunks"] == 0
    assert payload["answer"] == "the synthesised answer"


async def test_on_knowledge_search_error_payload_shape():
    emitter, published = _make_emitter()

    await emitter.on_knowledge_search(
        _make_knowledge_target(),
        "what is epicstaff",
        [],
        error="connection refused",
        duration_ms=30000,
    )

    assert len(published) == 1
    assert published[0]["type"] == "agent.knowledge_search"
    payload = _decode_payload(published[0])
    assert payload == {
        "collection_id": 10,
        "rag_id": 2,
        "rag_type": "naive",
        "retrieved_chunks": 0,
        "knowledge_query": "what is epicstaff",
        "rag_search_config": NaiveRagSearchConfig().model_dump(),
        "chunks": [],
        "answer": None,
        "token_usage": {},
        "duration_ms": 30000,
        "error": "connection refused",
    }


async def test_on_knowledge_search_masks_a_secret_named_in_the_query():
    emitter, published = _make_emitter()

    await emitter.on_knowledge_search(_make_knowledge_target(), "docs for api_key=sk-live-1", [])

    assert _decode_payload(published[0])["knowledge_query"] == "docs for api_key=***"


async def test_on_knowledge_search_success_payload_omits_error_key():
    emitter, published = _make_emitter()

    await emitter.on_knowledge_search(_make_knowledge_target(), "q", [])

    payload = _decode_payload(published[0])
    assert "error" not in payload


async def test_on_knowledge_search_publish_failure_does_not_propagate():
    client = MagicMock()

    async def failing_publish(stream: str, fields: dict, **options) -> None:
        raise RuntimeError("redis unavailable")

    client.publish = failing_publish

    emitter = RedisStreamToolEventEmitter(
        client=client,
        result_stream_prefix="agent.results",
        correlation_id="test-corr",
        result_stream_ttl_s=3600,
    )

    await emitter.on_knowledge_search(_make_knowledge_target(), "q", [])


# ---------------------------------------------------------------------------
# Knowledge-tool suppression of agent.tool_call / agent.tool_result
# ---------------------------------------------------------------------------


async def test_reported_knowledge_search_suppresses_live_tool_events():
    emitter, published = _make_emitter()
    emitter.register_knowledge_tool("search_docs_naive")

    await emitter.on_tool_call({"id": "call_1", "name": "search_docs_naive", "arguments": "{}"})
    await emitter.on_knowledge_search(_make_knowledge_target(), "q", [], duration_ms=40)
    await emitter.on_tool_result(
        ToolResult(tool_call_id="call_1", content="chunk text", is_error=False)
    )

    assert [fields["type"] for fields in published] == ["agent.knowledge_search"]


async def test_knowledge_search_that_never_reported_publishes_its_call_and_result(monkeypatch):
    clock = {"now": 100.0}
    monkeypatch.setattr(redis_tool_events, "monotonic", lambda: clock["now"])
    emitter, published = _make_emitter()
    emitter.register_knowledge_tool("search_docs_naive")
    await emitter.on_task_start("task_a", 0)

    await emitter.on_tool_call(
        {
            "id": "call_1",
            "name": "search_docs_naive",
            "arguments": '{"query": "refund policy", "token": "t-1"}',
        }
    )
    # The tool timeout cancels the search before it reaches on_knowledge_search.
    clock["now"] += 30
    await emitter.on_tool_result(
        ToolResult(
            tool_call_id="call_1",
            content="Tool 'search_docs_naive' timed out after 30s",
            is_error=True,
        )
    )

    assert [fields["type"] for fields in published] == [
        "agent.task_start",
        "agent.tool_call",
        "agent.tool_result",
    ]
    call_payload = _decode_payload(published[1])
    assert (call_payload["id"], call_payload["name"]) == ("call_1", "search_docs_naive")
    assert json.loads(call_payload["arguments"]) == {"query": "refund policy", "token": "***"}
    assert call_payload["task"] == {"name": "task_a", "order": 0}
    result_payload = _decode_payload(published[2])
    assert result_payload["content"] == "Tool 'search_docs_naive' timed out after 30s"
    assert result_payload["is_error"] is True
    assert result_payload["duration_ms"] == 30000


async def test_unregistered_tool_still_publishes_live_events():
    emitter, published = _make_emitter()
    emitter.register_knowledge_tool("search_docs_naive")

    await emitter.on_tool_call({"id": "call_1", "name": "other_tool", "arguments": "{}"})
    await emitter.on_tool_result(
        ToolResult(tool_call_id="call_1", content="result", is_error=False)
    )

    assert [fields["type"] for fields in published] == [
        "agent.tool_call",
        "agent.tool_result",
    ]


async def test_suppressed_knowledge_tool_step_does_not_consume_usage_delta():
    emitter, published = _make_emitter()
    emitter.register_knowledge_tool("search_docs_naive")

    await emitter.on_chunk(
        LLMChunk(usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15})
    )
    await emitter.on_tool_call({"id": "call_1", "name": "search_docs_naive", "arguments": "{}"})
    await emitter.on_knowledge_search(_make_knowledge_target(), "q", [])
    await emitter.on_tool_result(
        ToolResult(tool_call_id="call_1", content="chunk text", is_error=False)
    )

    await emitter.on_chunk(
        LLMChunk(usage={"prompt_tokens": 20, "completion_tokens": 8, "total_tokens": 28})
    )
    await emitter.on_tool_call({"id": "call_2", "name": "other_tool", "arguments": "{}"})

    assert [fields["type"] for fields in published] == ["agent.knowledge_search", "agent.tool_call"]
    payload = _decode_payload(published[1])
    # Neither the suppressed tool_call nor tool_result consumed a delta, so
    # the full accumulated usage from both chunks rolls into this event.
    assert payload["token_usage"] == {
        "prompt_tokens": 30,
        "completion_tokens": 13,
        "total_tokens": 43,
        "cached_prompt_tokens": 0,
        "cache_write_prompt_tokens": 0,
        "total_cost_usd": 0.0,
    }


# ---------------------------------------------------------------------------
# Per-run result stream + TTL
# ---------------------------------------------------------------------------


async def test_live_and_final_envelopes_all_go_to_per_run_stream_with_ttl():
    client, publish_calls = _make_recording_client()
    emitter = RedisStreamToolEventEmitter(
        client=client,
        result_stream_prefix="agent.results",
        correlation_id="run-a",
        result_stream_ttl_s=3600,
    )

    await emitter.on_task_start("task_a", 0)
    await emitter.on_tool_call({"id": "call_1", "name": "search", "arguments": "{}"})
    await emitter.on_tool_result(ToolResult(tool_call_id="call_1", content="hits"))
    await emitter.on_final(_make_loop_result())

    assert [call["fields"]["type"] for call in publish_calls] == [
        "agent.task_start",
        "agent.tool_call",
        "agent.tool_result",
        "agent.result",
    ]
    assert {call["stream"] for call in publish_calls} == {"agent.results:run-a"}
    assert {call["ttl_s"] for call in publish_calls} == {3600}


async def test_on_knowledge_search_reports_embedding_usage_as_token_usage():
    emitter, published = _make_emitter()

    await emitter.on_knowledge_search(
        _make_knowledge_target(),
        "q",
        [],
        usage=SearchUsage(embedding_tokens=12, embedding_cost_usd=0.0001),
    )

    assert _decode_payload(published[0])["token_usage"] == {
        "prompt_tokens": 12,
        "completion_tokens": 0,
        "total_tokens": 12,
        "total_cost_usd": 0.0001,
    }


async def test_on_knowledge_search_unpriced_embedding_usage_costs_zero():
    emitter, published = _make_emitter()

    await emitter.on_knowledge_search(
        _make_knowledge_target(), "q", [], usage=SearchUsage(embedding_tokens=12)
    )

    assert _decode_payload(published[0])["token_usage"]["total_cost_usd"] == 0.0


async def test_llm_fallback_published_live_with_task_and_error_class_only():
    emitter, published = _make_emitter()
    primary = LLMData(provider="openai", config=LLMConfigData(model="gpt-4o", custom_name="Key A", api_key="sk-a"))
    fallback = LLMData(provider="anthropic", config=LLMConfigData(model="claude-sonnet-4-5", api_key="sk-b"))
    error = litellm.RateLimitError("provider said: secret-ish text", llm_provider="openai", model="gpt-4o")

    await emitter.on_task_start("t", 1)
    await emitter.on_llm_fallback(primary, fallback, error)

    assert published[1]["type"] == "agent.llm_fallback"
    assert published[1]["correlation_id"] == "test-corr"
    assert _decode_payload(published[1]) == {
        "task": {"name": "t", "order": 1},
        "primary": {"config_name": "Key A", "model": "gpt-4o"},
        "fallback": {"config_name": None, "model": "claude-sonnet-4-5"},
        "error_type": "RateLimitError",
    }
    assert "secret-ish" not in published[1]["payload"]


async def test_live_publish_failure_logs_class_name_and_digest_only():
    """A publish error can quote the envelope it failed on, tool arguments included;
    the WARNING line names the class and digests the message."""
    secret_marker = "SENSITIVE_TOOL_ARGUMENTS_MARKER_24682"
    client = MagicMock()

    async def failing_publish(stream: str, fields: dict, **options) -> None:
        raise RuntimeError(f"redis refused: {secret_marker}")

    client.publish = failing_publish

    emitter = RedisStreamToolEventEmitter(
        client=client,
        result_stream_prefix="agent.results",
        correlation_id="test-corr",
        result_stream_ttl_s=3600,
    )

    with capture_logs_at("WARNING") as logs:
        await emitter.on_tool_call({"id": "call_1", "name": "search", "arguments": "{}"})

    warning_line = log_line_starting_with(logs, "failed to publish live agent.tool_call ")
    assert secret_marker not in warning_line
    assert "correlation_id=test-corr" in warning_line
    assert_masked_exception(warning_line, "RuntimeError")
