"""
The agent loop checks the session's token budget and the organisation's spend limits
before every LLM call and records
each call's usage in the session's Redis hash right after it, so a run is stopped
before it spends past the budget and the session total is live while the run goes on.

Driven through ``SingleTaskRunner`` with a real ``AgentResolver`` and ``DefaultAgentLoop``,
so the request's ``org_id``, ``session_id`` and ``token_budget`` reach the loop the way
they do in production. Redis is ``fakeredis``; the LLM is a scripted fake.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from functools import partial

import httpx
import pytest
from fakeredis import FakeAsyncRedis

from app.emitters.base import Emitter
from app.emitters.redis_tool_events import RedisStreamToolEventEmitter
from app.llm.client import LLMChunk, LLMClient, ToolCallFragment
from app.loop.agent_loop import DefaultAgentLoop
from app.loop.result import LoopResult
from app.resources.resolver import AgentResolver
from app.runners.deps import RunnerDependencies
from app.runners.single_task import SingleTaskRunner
from shared.knowledge import client as knowledge_client_module
from shared.knowledge.client import KnowledgeClient
from shared.models.agent_service import (
    AgentRequest,
    AgentSpec,
    CollectionSpec,
    RunType,
    SearchConfigEntry,
    ToolResult,
)
from shared.models.ai_providers import EmbedderConfigData, EmbedderData, LLMConfigData, LLMData
from shared.models.knowledge import NaiveRagSearchConfig
from shared.redis_keys.session_token_usage import session_token_usage_key
from tests.cancellation import never_cancelled
from tests.loop.test_default_agent_loop import RecordingStream
from tests.secret_sealing import agent_cryptographer

ORG_ID = 7
SESSION_ID = 42
SESSION_KEY = session_token_usage_key(SESSION_ID)

PRIMARY_LLM = LLMData(provider="openai", config=LLMConfigData(model="fake-model"))
FALLBACK_LLM = LLMData(provider="anthropic", config=LLMConfigData(model="claude-sonnet-4-5"))


class SnapshottingLLM(LLMClient):
    """Pops one scripted response per call; before replying, stores the session hash as it is."""

    def __init__(self, redis: FakeAsyncRedis, responses: list[list[LLMChunk]]) -> None:
        self._redis = redis
        self._responses = list(responses)
        self.called_models: list[str] = []
        self.session_hash_at_call_start: list[dict[str, str]] = []

    async def _reply(self, chunks: list[LLMChunk]) -> AsyncIterator[LLMChunk]:
        self.session_hash_at_call_start.append(await self._redis.hgetall(SESSION_KEY))

        for chunk in chunks:
            yield chunk

    def chat(self, messages, tools, model_config, *, stream, runtime_config=None):
        self.called_models.append(model_config["model"])
        return self._reply(self._responses.pop(0))


class FinalResultEmitter(Emitter):
    def __init__(self) -> None:
        self.finals: list[LoopResult] = []
        self.errors: list[Exception] = []

    async def on_start(self, request) -> None:
        pass

    async def on_chunk(self, chunk: LLMChunk) -> None:
        pass

    async def on_tool_call(self, call: object) -> None:
        pass

    async def on_tool_result(self, result: ToolResult) -> None:
        pass

    async def on_warning(self, message: str) -> None:
        pass

    async def on_final(self, result: LoopResult) -> None:
        self.finals.append(result)

    async def on_error(self, error: Exception) -> None:
        self.errors.append(error)


def _usage(prompt: int, completion: int, cached: int, cost: float) -> LLMChunk:
    return LLMChunk(
        usage={
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": prompt + completion,
            "cached_prompt_tokens": cached,
            "total_cost_usd": cost,
        }
    )


def _tool_call(call_id: str, usage: LLMChunk) -> list[LLMChunk]:
    return [
        LLMChunk(tool_call_fragment=ToolCallFragment(id=call_id, name="lookup", arguments_delta="{}")),
        LLMChunk(finish_reason="tool_calls"),
        usage,
    ]


def _final_answer(usage: LLMChunk) -> list[LLMChunk]:
    return [LLMChunk(delta_text="done"), LLMChunk(finish_reason="stop"), usage]


KNOWLEDGE_COLLECTION = CollectionSpec(
    unique_name="collection:5",
    collection_id=5,
    name="handbook",
    search_configs=[
        SearchConfigEntry(
            rag_id=2,
            rag_type="naive",
            search_config=NaiveRagSearchConfig(),
            embedder=EmbedderData(provider="openai", config=EmbedderConfigData(model="text-embedding-3-small")),
        )
    ],
)
KNOWLEDGE_TOOL = "search_handbook_naive"


async def _run(
    redis: FakeAsyncRedis,
    llm: SnapshottingLLM,
    token_budget: int | None,
    output_schema: dict | None = None,
    knowledge_client: KnowledgeClient | None = None,
    emitter: Emitter | None = None,
) -> Emitter:
    collections = [KNOWLEDGE_COLLECTION] if knowledge_client is not None else []
    agent = AgentSpec(
        id=1,
        name="test-agent",
        instructions="You are a test assistant.",
        llm=PRIMARY_LLM,
        fallback_llm=FALLBACK_LLM,
        max_iter=5,
        collection_refs=[collection.unique_name for collection in collections],
    )
    request = AgentRequest(
        correlation_id="test-corr",
        run_type=RunType.SINGLE_TASK,
        agents=[agent],
        collections=collections,
        payload={"task_instructions": "Look it up.", "output_schema": output_schema},
        org_id=ORG_ID,
        session_id=SESSION_ID,
        token_budget=token_budget,
    )
    runner = SingleTaskRunner(
        RunnerDependencies(
            resolver=AgentResolver(sandbox=None, mcp_gateway=None, knowledge_client=knowledge_client),
            loop=DefaultAgentLoop(llm, agent_cryptographer(), redis=redis),
        )
    )
    emitter = emitter or FinalResultEmitter()

    await runner.execute(request, emitter, is_cancelled=never_cancelled)

    return emitter


@pytest.fixture
def redis() -> FakeAsyncRedis:
    return FakeAsyncRedis(decode_responses=True)


async def test_session_at_its_token_budget_stops_the_run_before_any_llm_call(redis):
    await redis.hset(SESSION_KEY, mapping={"total_tokens": 1000, "prompt_tokens": 800})
    llm = SnapshottingLLM(redis, [_final_answer(_usage(10, 5, 0, 0.001))] * 2)

    emitter = await _run(redis, llm, token_budget=1000)

    assert emitter.errors == []
    (result,) = emitter.finals
    assert result.stop_reason == "token_budget_reached"
    # Neither the primary nor the fallback LLM was called.
    assert llm.called_models == []


async def test_each_llm_call_is_in_the_session_total_before_the_next_call_starts(redis):
    llm = SnapshottingLLM(
        redis,
        [
            _tool_call("c1", _usage(prompt=100, completion=20, cached=40, cost=0.0015)),
            _tool_call("c2", _usage(prompt=150, completion=30, cached=0, cost=0.0025)),
            _final_answer(_usage(prompt=200, completion=10, cached=0, cost=0.001)),
        ],
    )

    emitter = await _run(redis, llm, token_budget=10_000)

    assert emitter.errors == []
    (result,) = emitter.finals
    assert result.stop_reason == "completed"
    tracked = ("prompt_tokens", "completion_tokens", "total_tokens", "cached_prompt_tokens", "successful_requests")
    at_call_start = [
        {
            **{field: int(snapshot[field]) for field in tracked if field in snapshot},
            "total_cost_usd": round(float(snapshot.get("total_cost_usd", 0)), 6),
        }
        for snapshot in llm.session_hash_at_call_start
    ]
    assert at_call_start == [
        {"total_cost_usd": 0.0},
        {
            "prompt_tokens": 100,
            "completion_tokens": 20,
            "total_tokens": 120,
            "cached_prompt_tokens": 40,
            "successful_requests": 1,
            "total_cost_usd": 0.0015,
        },
        {
            "prompt_tokens": 250,
            "completion_tokens": 50,
            "total_tokens": 300,
            "cached_prompt_tokens": 40,
            "successful_requests": 2,
            "total_cost_usd": 0.004,
        },
    ]


async def _organisation_at_its_yearly_limit(redis: FakeAsyncRedis) -> None:
    year = datetime.now(UTC).year
    await redis.hset(f"org:{ORG_ID}:spend:limits", mapping={"year": "100.00"})
    await redis.set(f"org:{ORG_ID}:spend:year:{year}", "100")


async def test_organisation_at_its_spend_limit_stops_the_run_before_any_llm_call(redis):
    await _organisation_at_its_yearly_limit(redis)
    llm = SnapshottingLLM(redis, [_final_answer(_usage(10, 5, 0, 0.001))] * 2)

    emitter = await _run(redis, llm, token_budget=None)

    assert emitter.errors == []
    (result,) = emitter.finals
    assert result.stop_reason == "spend_limit_reached"
    # Neither the primary nor the fallback LLM was called.
    assert llm.called_models == []


async def _session_at_its_token_budget(redis: FakeAsyncRedis) -> int:
    await redis.hset(SESSION_KEY, mapping={"total_tokens": 1000})
    return 1000


ANSWER_SCHEMA = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]}


@pytest.mark.parametrize(
    ("refuse", "stop_reason"),
    [
        pytest.param(_session_at_its_token_budget, "token_budget_reached", id="token-budget"),
        pytest.param(_organisation_at_its_yearly_limit, "spend_limit_reached", id="spend-limit"),
    ],
)
async def test_task_with_an_output_schema_is_not_retried_after_a_refused_llm_call(redis, refuse, stop_reason):
    # Each arrangement returns the run's token budget: the session's, or none for the spend limit.
    token_budget = await refuse(redis)
    llm = SnapshottingLLM(redis, [_final_answer(_usage(10, 5, 0, 0.001))] * 5)

    emitter = await _run(redis, llm, token_budget=token_budget, output_schema=ANSWER_SCHEMA)

    # A refusal is a stop, not a schema failure: the session ends stopped, not in error.
    assert emitter.errors == []
    (result,) = emitter.finals
    assert result.stop_reason == stop_reason
    assert llm.called_models == []


SPEND_LIMIT_REFUSAL = {
    "type": "client_error",
    "errors": [
        {
            "code": "spend_limit_reached",
            "detail": "This organization reached its monthly spend limit ($500.00).",
            "attr": None,
            "context": {
                "period": "month",
                "limit_usd": "500.00",
                "spent_usd": "500.210000",
                "resets_at": "2027-01-01T00:00:00Z",
            },
        }
    ],
}


async def test_knowledge_search_refused_for_the_spend_limit_ends_the_run_without_another_llm_call(
    redis, monkeypatch
):
    search_requests: list[dict] = []

    def knowledge_service(request: httpx.Request) -> httpx.Response:
        search_requests.append(json.loads(request.content))
        return httpx.Response(429, json=SPEND_LIMIT_REFUSAL)

    # knowledge_new is the external service here: its HTTP answers come from this transport.
    monkeypatch.setattr(
        knowledge_client_module.httpx,
        "AsyncClient",
        partial(httpx.AsyncClient, transport=httpx.MockTransport(knowledge_service)),
    )
    knowledge_client = KnowledgeClient("http://knowledge.test/")
    await knowledge_client.start()
    search_call = [
        LLMChunk(
            tool_call_fragment=ToolCallFragment(
                id="c1", name=KNOWLEDGE_TOOL, arguments_delta='{"query": "refund policy"}'
            )
        ),
        LLMChunk(finish_reason="tool_calls"),
        _usage(10, 5, 0, 0.001),
    ]
    llm = SnapshottingLLM(redis, [search_call, _final_answer(_usage(10, 5, 0, 0.001))])

    try:
        emitter = await _run(redis, llm, token_budget=None, knowledge_client=knowledge_client)
    finally:
        await knowledge_client.stop()

    assert emitter.errors == []
    (result,) = emitter.finals
    assert result.stop_reason == "spend_limit_reached"
    # Only the call that asked for the search: the refusal is not handed back to the model.
    assert llm.called_models == ["openai/fake-model"]
    assert [(body["org_id"], body["session_id"]) for body in search_requests] == [(ORG_ID, SESSION_ID)]


@pytest.mark.parametrize(
    "refuse",
    [
        pytest.param(_session_at_its_token_budget, id="token-budget"),
        pytest.param(_organisation_at_its_yearly_limit, id="spend-limit"),
    ],
)
async def test_a_refused_llm_call_puts_no_prompt_in_the_audit(redis, refuse):
    token_budget = await refuse(redis)
    llm = SnapshottingLLM(redis, [_final_answer(_usage(10, 5, 0, 0.001))] * 2)
    stream = RecordingStream()
    emitter = RedisStreamToolEventEmitter(stream, "agent.results", "test-corr", result_stream_ttl_s=60)

    await _run(redis, llm, token_budget=token_budget, emitter=emitter)

    # The prompt never reached the model, so the audit must not say it was sent.
    assert llm.called_models == []
    published_types = [fields["type"] for fields in stream.published]
    assert "agent.llm_request" not in published_types
    assert "agent.llm_reply" not in published_types
