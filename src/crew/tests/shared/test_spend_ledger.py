"""The shared spend ledger's session part: ``record`` adds each LLM call to the
session's running total, ``check`` refuses a call once the per-run token budget is
used, and neither one lets a Redis failure break the LLM call around it."""

import fakeredis
import pytest

from src.shared.models.sessions import TokenUsage
from src.shared.spend import SpendSource, TokenBudgetReached, check, record

ORG_ID = 7
SESSION_ID = 42
SESSION_KEY = f"session:{SESSION_ID}:token_usage"


@pytest.fixture
def redis_client():
    client = fakeredis.FakeRedis(decode_responses=True)
    yield client
    client.close()


@pytest.fixture
def unreachable_redis():
    server = fakeredis.FakeServer()
    server.connected = False
    return fakeredis.FakeRedis(server=server, decode_responses=True)


def test_record_adds_every_call_to_the_session_total(redis_client):
    first_call = TokenUsage(
        prompt_tokens=1000,
        completion_tokens=50,
        total_tokens=1050,
        cached_prompt_tokens=400,
        cache_write_prompt_tokens=100,
        total_cost_usd=0.000765,
    )
    # A model without a known price costs 0, and its tokens still count.
    unpriced_call = TokenUsage(
        prompt_tokens=200,
        completion_tokens=20,
        total_tokens=220,
        cached_prompt_tokens=40,
        cache_write_prompt_tokens=60,
        total_cost_usd=0.0,
    )

    for usage in (first_call, unpriced_call):
        record(
            redis_client,
            org_id=ORG_ID,
            usage=usage,
            source=SpendSource.AGENT,
            session_id=SESSION_ID,
        )

    stored = redis_client.hgetall(SESSION_KEY)
    assert {field: int(value) for field, value in stored.items() if field != "total_cost_usd"} == {
        "prompt_tokens": 1200,
        "completion_tokens": 70,
        "total_tokens": 1270,
        "cached_prompt_tokens": 440,
        "cache_write_prompt_tokens": 160,
        "successful_requests": 2,
    }
    assert float(stored["total_cost_usd"]) == pytest.approx(0.000765)
    assert 23 * 60 * 60 < redis_client.ttl(SESSION_KEY) <= 24 * 60 * 60


def test_record_returns_normally_when_redis_fails(unreachable_redis):
    record(
        unreachable_redis,
        org_id=ORG_ID,
        usage=TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15, total_cost_usd=0.01),
        source=SpendSource.AGENT,
        session_id=SESSION_ID,
    )


@pytest.mark.parametrize(
    ("session_total_tokens", "token_budget", "refused"),
    [
        pytest.param(999, 1000, False, id="under-budget-allowed"),
        pytest.param(1000, 1000, True, id="at-budget-refused"),
        pytest.param(10_000_000, None, False, id="no-budget-never-refused"),
    ],
)
def test_check_refuses_a_call_once_the_session_used_its_token_budget(
    redis_client, session_total_tokens, token_budget, refused
):
    redis_client.hset(SESSION_KEY, mapping={"total_tokens": session_total_tokens})

    if refused:
        with pytest.raises(TokenBudgetReached):
            check(redis_client, org_id=ORG_ID, session_id=SESSION_ID, token_budget=token_budget)
    else:
        check(redis_client, org_id=ORG_ID, session_id=SESSION_ID, token_budget=token_budget)


def test_check_allows_the_call_when_redis_fails(unreachable_redis):
    check(unreachable_redis, org_id=ORG_ID, session_id=SESSION_ID, token_budget=1)
