"""The shared spend ledger: ``record`` adds each LLM call to the session's running total
and to the organisation's period counters, ``check`` refuses a call once the per-run
token budget or an organisation spend limit is used, and neither one lets a Redis
failure break the LLM call around it."""

from datetime import UTC, datetime
from decimal import Decimal

import fakeredis
import pytest

from src.shared.models.sessions import TokenUsage
from src.shared.spend import SpendLimitReached, SpendSource, TokenBudgetReached, check, record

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


# --- The organisation part: period counters, the per-source breakdown and the limits. ---

ORG_KEY = f"org:{ORG_ID}:spend"
DAY_SECONDS = 24 * 60 * 60


@pytest.mark.parametrize(
    ("now", "day", "week", "month", "year"),
    [
        pytest.param(
            datetime(2026, 12, 7, 9, 30, tzinfo=UTC), "2026-12-07", "2026-W50", "2026-12", "2026", id="monday"
        ),
        pytest.param(
            datetime(2026, 12, 31, 23, 59, tzinfo=UTC), "2026-12-31", "2026-W53", "2026-12", "2026", id="year-end"
        ),
        # The ISO week of 1 January can still belong to the year before.
        pytest.param(
            datetime(2027, 1, 1, 0, 0, tzinfo=UTC), "2027-01-01", "2026-W53", "2027-01", "2027", id="new-year"
        ),
    ],
)
def test_record_adds_the_cost_to_the_organisations_period_counters_and_source(
    redis_client, now, day, week, month, year
):
    record(
        redis_client,
        org_id=ORG_ID,
        usage=TokenUsage(prompt_tokens=100, completion_tokens=10, total_tokens=110, total_cost_usd=1.5),
        source=SpendSource.AGENT,
        now=now,
    )

    expected_ttl_days = {
        f"{ORG_KEY}:day:{day}": 3,
        f"{ORG_KEY}:week:{week}": 15,
        f"{ORG_KEY}:month:{month}": 63,
        f"{ORG_KEY}:year:{year}": 400,
    }
    stored = {key: redis_client.get(key) for key in expected_ttl_days}
    assert {key: value and float(value) for key, value in stored.items()} == {
        key: pytest.approx(1.5) for key in expected_ttl_days
    }
    for key, ttl_days in expected_ttl_days.items():
        assert ttl_days * DAY_SECONDS - 60 < redis_client.ttl(key) <= ttl_days * DAY_SECONDS, key

    by_source_key = f"{ORG_KEY}:day:{day}:by_source"
    assert {source: float(value) for source, value in redis_client.hgetall(by_source_key).items()} == {
        "agent": pytest.approx(1.5)
    }
    assert 3 * DAY_SECONDS - 60 < redis_client.ttl(by_source_key) <= 3 * DAY_SECONDS


CHECKED_AT = datetime(2026, 12, 7, 15, 30, tzinfo=UTC)


def _spent(redis_client, *, day: str, month: str = "0") -> None:
    redis_client.set(f"{ORG_KEY}:day:2026-12-07", day)
    redis_client.set(f"{ORG_KEY}:month:2026-12", month)


def test_check_allows_a_call_just_under_the_limit(redis_client):
    redis_client.hset(f"{ORG_KEY}:limits", mapping={"day": "10", "month": "50"})
    _spent(redis_client, day="9.999999")

    check(redis_client, org_id=ORG_ID, now=CHECKED_AT)


@pytest.mark.parametrize(
    ("day_spent", "month_spent", "period", "limit", "spent", "resets_at"),
    [
        pytest.param(
            "10", "10", "day", Decimal("10"), Decimal("10"), datetime(2026, 12, 8, tzinfo=UTC), id="day-reached"
        ),
        # Both reached: the month blocks work for longer, so it is the one named.
        pytest.param(
            "10", "50", "month", Decimal("50"), Decimal("50"), datetime(2027, 1, 1, tzinfo=UTC), id="longest-named"
        ),
    ],
)
def test_check_refuses_at_the_limit_and_names_the_longest_period_reached(
    redis_client, day_spent, month_spent, period, limit, spent, resets_at
):
    redis_client.hset(f"{ORG_KEY}:limits", mapping={"day": "10", "month": "50"})
    _spent(redis_client, day=day_spent, month=month_spent)

    with pytest.raises(SpendLimitReached) as refused:
        check(redis_client, org_id=ORG_ID, now=CHECKED_AT)

    assert (refused.value.period, refused.value.limit_usd, refused.value.spent_usd, refused.value.resets_at) == (
        period,
        limit,
        spent,
        resets_at,
    )


def test_check_without_a_limits_hash_never_refuses(redis_client):
    _spent(redis_client, day="1000000", month="1000000")

    check(redis_client, org_id=ORG_ID, now=CHECKED_AT)
