"""The LLM call metrics of LiteLLMClient: calls by outcome, attempts and duration."""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock

import litellm
import pytest
from prometheus_client import REGISTRY

from app.llm.litellm_client import LiteLLMClient
from app.llm.retry import RetryPolicy
from tests.llm.test_litellm_client import (
    MESSAGES,
    _aiter,
    _chunk,
    collect,
    make_pool_with_router,
)

PROVIDERS = ("openai", "gpt-4o")


def _router(acompletion) -> MagicMock:
    router = MagicMock()
    router.model_list = [{"model_name": "synth-model-001"}]
    router.acompletion = acompletion
    return router


def _counts() -> dict[str, float]:
    """The LLM metrics of the providers these tests use, by a short name."""
    counts = {}
    for provider in PROVIDERS:
        labels = {"provider": provider}
        counts[f"{provider} ok"] = _value("epicstaff_llm_calls_total", {**labels, "outcome": "ok"})
        counts[f"{provider} error"] = _value(
            "epicstaff_llm_calls_total", {**labels, "outcome": "error"}
        )
        counts[f"{provider} attempts"] = _value("epicstaff_llm_call_attempts_total", labels)
        counts[f"{provider} timed"] = _value("epicstaff_llm_call_duration_seconds_count", labels)
    return counts


def _value(name: str, labels: dict[str, str]) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0


def _added(before: dict[str, float]) -> dict[str, float]:
    """What the metrics grew by since `before`, without the ones that did not change."""
    return {
        name: value - before[name] for name, value in _counts().items() if value != before[name]
    }


@pytest.fixture
def no_retry_waits(monkeypatch):
    async def fake_sleep(delay):
        pass

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)


async def _answer(**kwargs):
    return _aiter([_chunk(content="hi"), _chunk(finish_reason="stop")])


async def test_a_successful_call_counts_one_call_one_attempt_and_its_duration():
    client = LiteLLMClient(
        retry=RetryPolicy(max_retries=0), pool=make_pool_with_router(_router(_answer))
    )
    before = _counts()

    await collect(client, MESSAGES, [], {"model": "openai/gpt-4o"})

    assert _added(before) == {"openai ok": 1, "openai attempts": 1, "openai timed": 1}


async def test_a_call_that_succeeds_after_two_retries_counts_one_call_and_three_attempts(
    no_retry_waits,
):
    attempts = []

    async def fails_twice(**kwargs):
        attempts.append(1)
        if len(attempts) < 3:
            raise litellm.RateLimitError("throttled", llm_provider="openai", model="gpt-4o")
        return await _answer()

    client = LiteLLMClient(
        retry=RetryPolicy(max_retries=3, jitter=0.0),
        pool=make_pool_with_router(_router(fails_twice)),
    )
    before = _counts()

    await collect(client, MESSAGES, [], {"model": "openai/gpt-4o"})

    assert _added(before) == {"openai ok": 1, "openai attempts": 3, "openai timed": 1}


async def test_a_call_that_fails_every_attempt_counts_one_error_and_still_raises(
    no_retry_waits,
):
    async def always_throttled(**kwargs):
        raise litellm.RateLimitError("throttled", llm_provider="openai", model="gpt-4o")

    client = LiteLLMClient(
        retry=RetryPolicy(max_retries=2, jitter=0.0),
        pool=make_pool_with_router(_router(always_throttled)),
    )
    before = _counts()

    with pytest.raises(litellm.RateLimitError):
        await collect(client, MESSAGES, [], {"model": "openai/gpt-4o"})

    assert _added(before) == {"openai error": 1, "openai attempts": 3, "openai timed": 1}


async def test_a_model_without_a_provider_prefix_is_counted_under_its_whole_name():
    client = LiteLLMClient(
        retry=RetryPolicy(max_retries=0), pool=make_pool_with_router(_router(_answer))
    )
    before = _counts()

    await collect(client, MESSAGES, [], {"model": "gpt-4o"})

    assert _added(before) == {"gpt-4o ok": 1, "gpt-4o attempts": 1, "gpt-4o timed": 1}
