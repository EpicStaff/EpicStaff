"""
The agent loop checks the session's token budget before every LLM call and records
each call's usage in the session's Redis hash right after it, so a run is stopped
before it spends past the budget and the session total is live while the run goes on.

Driven through ``SingleTaskRunner`` with a real ``AgentResolver`` and ``DefaultAgentLoop``,
so the request's ``org_id``, ``session_id`` and ``token_budget`` reach the loop the way
they do in production. Redis is ``fakeredis``; the LLM is a scripted fake.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from fakeredis import FakeAsyncRedis

from app.emitters.base import Emitter
from app.llm.client import LLMChunk, LLMClient, ToolCallFragment
from app.loop.agent_loop import DefaultAgentLoop
from app.resources.resolver import AgentResolver
from app.runners.deps import RunnerDependencies
from app.runners.single_task import SingleTaskRunner
from shared.models.agent_service import AgentRequest, AgentSpec, LoopResult, RunType, ToolResult
from shared.models.ai_providers import LLMConfigData, LLMData
from shared.redis_keys.session_token_usage import session_token_usage_key
from tests.cancellation import never_cancelled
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


async def _run(redis: FakeAsyncRedis, llm: SnapshottingLLM, token_budget: int | None) -> FinalResultEmitter:
    agent = AgentSpec(
        id=1,
        name="test-agent",
        instructions="You are a test assistant.",
        llm=PRIMARY_LLM,
        fallback_llm=FALLBACK_LLM,
        max_iter=5,
    )
    request = AgentRequest(
        correlation_id="test-corr",
        run_type=RunType.SINGLE_TASK,
        agents=[agent],
        payload={"task_instructions": "Look it up."},
        org_id=ORG_ID,
        session_id=SESSION_ID,
        token_budget=token_budget,
    )
    runner = SingleTaskRunner(
        RunnerDependencies(
            resolver=AgentResolver(sandbox=None, mcp_gateway=None),
            loop=DefaultAgentLoop(llm, agent_cryptographer(), redis=redis),
        )
    )
    emitter = FinalResultEmitter()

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
