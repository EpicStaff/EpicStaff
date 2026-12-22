"""Decision model questions answered by a decision provider through LiteLLM.

Only the provider's HTTP reply is faked (`provider_http`): LiteLLM builds the request, reads
the reply and raises its own errors, so a LiteLLM update that changes any of them shows here.
"""

import json
import traceback
from datetime import UTC, datetime

import httpx
import pytest
from fakeredis import FakeAsyncRedis
from loguru import logger
from src.shared.models.decision_models import DECISION_QUESTIONS_ADAPTER, DecisionConfigData
from src.shared.redis_keys import session_token_usage_key
from src.shared.redis_keys.org_spend import (
    org_spend_by_source_key,
    org_spend_limits_key,
    org_spend_period_key,
)
from src.shared.spend import SpendLimitReached, TokenBudgetReached
from src.shared.decision_models.adapter import DecisionModelError, evaluate

ORG_ID = 7
SESSION_ID = 42
KEY = "provider-key-value"
PROVIDER_TEXT = "text-only-the-provider-writes"
LAYA_URL = "https://laya.internal.example:8443"

STATE = {"company": "Acme Robotics"}
QUESTIONS = DECISION_QUESTIONS_ADAPTER.validate_python(
    {
        "is_engineering": {"type": "noul", "instructions": "Is this an engineering company?"},
        "department": {
            "type": "choice",
            "instructions": "Department",
            "criteria": {"engineering": "Eng", "sales": "Sales"},
        },
        "size": {"type": "score", "instructions": "Size", "criteria": ["small", "medium", "large"]},
    }
)

# The decision model answer format: TypeSafe and the self-hosted providers answer in it. LiteLLM refuses
# a score answer without `legend`.
DECISION_MODEL_REPLY = {
    "model": "jev-1.14.0",
    "answers": {
        "is_engineering": {"type": "noul", "noul": 0.93},
        "department": {
            "type": "choice",
            "choice": "engineering",
            "confidence": 0.9,
            "probabilities": {"engineering": 0.9, "sales": 0.1},
        },
        "size": {
            "type": "score",
            "score": 0.48,
            "confidence": 0.26,
            "legend": {"0": "small", "1": "medium", "2": "large"},
            "probabilities": {"0": 0.53, "1": 0.45, "2": 0.02},
        },
    },
    "usage": {"input_tokens": 377, "output_tokens": 64},
}
# OpenAI's Decisions format. LiteLLM refuses a score probability without `label`.
OPENAI_REPLY = {
    "model": "gpt-6-luna",
    "answers": [
        {"type": "predicate", "name": "is_engineering", "probability": 0.93},
        {
            "type": "choice",
            "name": "department",
            "choice": "engineering",
            "confidence": 0.9,
            "probabilities": [
                {"value": "engineering", "probability": 0.9},
                {"value": "sales", "probability": 0.1},
            ],
        },
        {
            "type": "score",
            "name": "size",
            "score": 0.48,
            "confidence": 0.26,
            "probabilities": [
                {"value": 0, "label": "small", "probability": 0.53},
                {"value": 1, "label": "medium", "probability": 0.45},
                {"value": 2, "label": "large", "probability": 0.02},
            ],
        },
    ],
    "usage": {"input_tokens": 420, "output_tokens": 0, "total_tokens": 420},
}
ANSWERS = {
    "is_engineering": {"type": "noul", "noul": 0.93},
    "department": {
        "type": "choice",
        "choice": "engineering",
        "confidence": 0.9,
        "probabilities": {"engineering": 0.9, "sales": 0.1},
    },
    "size": {
        "type": "score",
        "score": 0.48,
        "confidence": 0.26,
        "probabilities": {"0": 0.53, "1": 0.45, "2": 0.02},
    },
}


def typesafe_config(**overrides) -> DecisionConfigData:
    return DecisionConfigData(
        **{
            "id": 1,
            "provider": "typesafe",
            "model_name": "typesafe/jev-1.14.0",
            "api_key": KEY,
            **overrides,
        }
    )


def openai_config() -> DecisionConfigData:
    return DecisionConfigData(id=2, provider="openai", model_name="gpt-6-luna", api_key=KEY)


def laya_config() -> DecisionConfigData:
    """A self-hosted provider: its address is the config's own, and it needs no key."""
    return DecisionConfigData(
        id=3, provider="laya", model_name="laya/english", connection={"api_base": LAYA_URL}
    )


@pytest.fixture
def redis():
    return FakeAsyncRedis(decode_responses=True)


@pytest.fixture
def logs():
    lines: list[str] = []
    sink_id = logger.add(lines.append, level="TRACE")
    yield lines
    logger.remove(sink_id)


async def ask(
    config: DecisionConfigData,
    redis=None,
    token_budget: int | None = None,
    questions=QUESTIONS,
):
    return await evaluate(
        config,
        STATE,
        questions,
        redis=redis,
        org_id=ORG_ID,
        session_id=SESSION_ID,
        token_budget=token_budget,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("config", "reply", "url", "authorization", "model_version", "tokens", "cost"),
    [
        pytest.param(
            typesafe_config(),
            DECISION_MODEL_REPLY,
            "https://api.typesafe.ai/v1/systemone",
            f"Bearer {KEY}",
            "jev-1.14.0",
            (377, 64, 441),
            0.000015834,
            id="typesafe",
        ),
        pytest.param(
            openai_config(),
            OPENAI_REPLY,
            "https://api.openai.com/v1/decisions",
            f"Bearer {KEY}",
            "gpt-6-luna",
            (420, 0, 420),
            0.000042,
            id="openai",
        ),
        pytest.param(
            laya_config(),
            {**DECISION_MODEL_REPLY, "model": "english"},
            f"{LAYA_URL}/v1/systemone",
            None,
            "english",
            (377, 64, 441),
            0.0,
            id="base-url-without-a-key-or-a-price",
        ),
    ],
)
async def test_a_provider_is_called_at_its_address_and_its_answers_tokens_and_cost_come_back(
    provider_http, config, reply, url, authorization, model_version, tokens, cost
):
    provider_http.reply = httpx.Response(200, json=reply)

    result, usage = await ask(config)

    [request] = provider_http.requests
    assert (request.method, str(request.url)) == ("POST", url)
    assert request.headers.get("Authorization") == authorization
    body = request.content.decode()
    assert "Acme Robotics" in body
    assert all(name in body for name in QUESTIONS)
    assert result.model_dump() == {
        "answers": ANSWERS,
        "provider": config.provider,
        "model_version": model_version,
    }
    assert (usage.prompt_tokens, usage.completion_tokens, usage.total_tokens) == tokens
    assert usage.successful_requests == 1
    assert usage.total_cost_usd == pytest.approx(cost)


BLANK_TEXT_QUESTIONS = {
    "is_engineering": {
        "type": "noul",
        "instructions": "Is this an engineering company?",
        "criteria": {"true": "Builds software", "false": "  "},
    },
    "department": {
        "type": "choice",
        "instructions": "Department",
        "criteria": {"engineering": "Eng", "sales": "", "legal": "  "},
    },
    "is_public": {
        "type": "noul",
        "instructions": "Is it listed?",
        "criteria": {"true": "", "false": "  "},
    },
}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("config", "reply", "sent_questions"),
    [
        pytest.param(
            openai_config(),
            {
                **OPENAI_REPLY,
                "answers": [
                    *OPENAI_REPLY["answers"][:2],
                    {"type": "predicate", "name": "is_public", "probability": 0.2},
                ],
            },
            [
                {
                    "type": "predicate",
                    "name": "is_engineering",
                    "instructions": (
                        "Is this an engineering company?\n\nAnswer true when: Builds software"
                    ),
                },
                {
                    "type": "choice",
                    "name": "department",
                    "instructions": "Department",
                    "choices": [
                        {"value": "engineering", "description": "Eng"},
                        {"value": "sales"},
                        {"value": "legal"},
                    ],
                },
                {"type": "predicate", "name": "is_public", "instructions": "Is it listed?"},
            ],
            id="openai-leaves-them-out",
        ),
        pytest.param(
            typesafe_config(),
            {
                **DECISION_MODEL_REPLY,
                "answers": {
                    "department": DECISION_MODEL_REPLY["answers"]["department"],
                    "is_engineering": DECISION_MODEL_REPLY["answers"]["is_engineering"],
                    "is_public": {"type": "noul", "noul": 0.2},
                },
            },
            BLANK_TEXT_QUESTIONS,
            id="typesafe-gets-them-as-stored",
        ),
    ],
)
async def test_blank_descriptions_in_the_sent_questions(
    provider_http, config, reply, sent_questions
):
    provider_http.reply = httpx.Response(200, json=reply)

    await ask(
        config, questions=DECISION_QUESTIONS_ADAPTER.validate_python(BLANK_TEXT_QUESTIONS)
    )

    [request] = provider_http.requests
    assert json.loads(request.content)["questions"] == sent_questions


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reported",
    [
        pytest.param({}, id="missing"),
        pytest.param({"model": "jev-1.14.0; <script>"}, id="not-a-plain-name"),
        pytest.param({"model": "j" * 129}, id="too-long"),
    ],
)
async def test_the_model_version_is_the_configured_model_when_the_reported_one_is_unusable(
    provider_http, reported
):
    unnamed = {key: value for key, value in DECISION_MODEL_REPLY.items() if key != "model"}
    provider_http.reply = httpx.Response(200, json={**unnamed, **reported})

    result, _ = await ask(typesafe_config(model_name="typesafe/jev-1.13.0"))

    assert result.model_version == "typesafe/jev-1.13.0"


def refusal(status: int) -> httpx.Response:
    return httpx.Response(status, json={"error": {"message": f"{PROVIDER_TEXT} {KEY}"}})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("config", "reply", "message"),
    [
        pytest.param(
            typesafe_config(),
            refusal(400),
            "The provider refused the request (HTTP 400).",
            id="400",
        ),
        pytest.param(
            typesafe_config(),
            refusal(422),
            "The provider refused the request (HTTP 422).",
            id="422",
        ),
        pytest.param(
            typesafe_config(), refusal(401), "The provider rejected the API key.", id="401"
        ),
        pytest.param(
            typesafe_config(), refusal(403), "The provider rejected the API key.", id="403"
        ),
        # LiteLLM raises another class for OpenAI's 403 than for every other provider's.
        pytest.param(
            openai_config(), refusal(403), "The provider rejected the API key.", id="openai-403"
        ),
        pytest.param(
            typesafe_config(), refusal(429), "The provider's rate limit was reached.", id="429"
        ),
        pytest.param(
            typesafe_config(), refusal(404), "The provider returned HTTP 404.", id="404"
        ),
        pytest.param(openai_config(), refusal(402), "The provider returned HTTP 402.", id="402"),
        pytest.param(
            typesafe_config(),
            refusal(500),
            "The provider failed or returned a malformed answer.",
            id="500",
        ),
        pytest.param(
            typesafe_config(),
            refusal(503),
            "The provider failed or returned a malformed answer.",
            id="503",
        ),
        pytest.param(
            typesafe_config(),
            httpx.Response(200, json={"unexpected": f"{PROVIDER_TEXT} {KEY}"}),
            "The provider failed or returned a malformed answer.",
            id="unknown-fields",
        ),
        pytest.param(
            typesafe_config(),
            httpx.Response(200, text=f"<html>{PROVIDER_TEXT} {KEY}</html>"),
            "The provider is unreachable or its answer could not be read.",
            id="not-json",
        ),
        pytest.param(
            typesafe_config(),
            httpx.ConnectError(f"{PROVIDER_TEXT} {KEY}"),
            "The provider is unreachable or its answer could not be read.",
            id="no-connection",
        ),
        pytest.param(
            typesafe_config(),
            httpx.ReadTimeout(f"{PROVIDER_TEXT} {KEY}"),
            "The provider did not answer in time.",
            id="timeout",
        ),
        pytest.param(
            typesafe_config(), refusal(408), "The provider did not answer in time.", id="408"
        ),
        pytest.param(
            typesafe_config(), refusal(504), "The provider did not answer in time.", id="504"
        ),
        # LiteLLM raises its HTTP 400 error for it, though no provider refused anything.
        pytest.param(
            typesafe_config(provider="nosuch", model_name="nosuch/rainbow"),
            None,
            "The provider call failed.",
            id="provider-litellm-does-not-know",
        ),
    ],
)
async def test_a_failed_call_gives_our_own_text_and_records_no_usage(
    provider_http, redis, logs, config, reply, message
):
    provider_http.reply = reply

    with pytest.raises(DecisionModelError) as caught:
        await ask(config, redis)

    assert str(caught.value) == message
    # What any caller that logs the error would write, its chained errors included.
    written = "".join(traceback.format_exception(caught.value)) + "".join(logs)
    assert KEY not in written
    assert PROVIDER_TEXT not in written
    assert await redis.exists(session_token_usage_key(SESSION_ID)) == 0
    if isinstance(reply, httpx.Response):
        assert len(provider_http.requests) == 1
    if reply is None:
        assert provider_http.requests == []


@pytest.mark.asyncio
async def test_a_provider_gets_30_seconds_to_answer(provider_http):
    provider_http.reply = httpx.Response(200, json=DECISION_MODEL_REPLY)

    await ask(typesafe_config())

    assert provider_http.requests[0].extensions["timeout"]["read"] == 30


def typesafe_reply(**answers) -> dict:
    """The TypeSafe reply with the given answers replaced; None leaves the answer out."""
    merged = {**DECISION_MODEL_REPLY["answers"], **answers}
    return {
        **DECISION_MODEL_REPLY,
        "answers": {name: answer for name, answer in merged.items() if answer is not None},
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("config", "reply", "message", "tokens", "cost"),
    [
        pytest.param(
            openai_config(),
            {
                **OPENAI_REPLY,
                "answers": [
                    OPENAI_REPLY["answers"][0],
                    {"type": "refusal", "name": "department"},
                    OPENAI_REPLY["answers"][2],
                ],
            },
            "No answer for question 'department'.",
            420,
            0.000042,
            id="refused-by-the-model",
        ),
        pytest.param(
            typesafe_config(),
            typesafe_reply(size=None),
            "No answer for question 'size'.",
            441,
            0.000015834,
            id="missing",
        ),
        pytest.param(
            typesafe_config(),
            typesafe_reply(is_engineering=DECISION_MODEL_REPLY["answers"]["size"]),
            "No answer for question 'is_engineering'.",
            441,
            0.000015834,
            id="wrong-type",
        ),
        pytest.param(
            typesafe_config(),
            typesafe_reply(
                department={**DECISION_MODEL_REPLY["answers"]["department"], "choice": "legal"}
            ),
            "Answer for question 'department' chose an option that was not asked.",
            441,
            0.000015834,
            id="option-not-asked",
        ),
        # LiteLLM passes it on as a good answer.
        pytest.param(
            typesafe_config(),
            typesafe_reply(is_engineering={"type": "noul", "noul": 85}),
            "The provider failed or returned a malformed answer.",
            441,
            0.000015834,
            id="impossible-value",
        ),
    ],
)
async def test_an_unusable_answer_fails_the_entry_and_its_usage_is_still_recorded(
    provider_http, redis, config, reply, message, tokens, cost
):
    provider_http.reply = httpx.Response(200, json=reply)

    with pytest.raises(DecisionModelError) as caught:
        await ask(config, redis)

    assert str(caught.value) == message
    session_usage = await redis.hgetall(session_token_usage_key(SESSION_ID))
    assert int(session_usage["total_tokens"]) == tokens
    by_source = await redis.hgetall(org_spend_by_source_key(ORG_ID, datetime.now(UTC)))
    assert float(by_source["classification"]) == pytest.approx(cost)


@pytest.mark.asyncio
async def test_a_negative_token_count_does_not_lower_the_recorded_usage(provider_http, redis):
    await redis.hset(session_token_usage_key(SESSION_ID), mapping={"total_tokens": 1000})
    provider_http.reply = httpx.Response(
        200,
        json={**DECISION_MODEL_REPLY, "usage": {"input_tokens": -900, "output_tokens": 64}},
    )

    await ask(typesafe_config(), redis)

    session_usage = await redis.hgetall(session_token_usage_key(SESSION_ID))
    assert int(session_usage["total_tokens"]) == 1064


async def org_at_its_day_limit(redis) -> None:
    await redis.hset(org_spend_limits_key(ORG_ID), mapping={"day": "0.50"})
    await redis.set(org_spend_period_key(ORG_ID, "day", datetime.now(UTC)), "0.50")


async def session_at_its_token_budget(redis) -> None:
    await redis.hset(session_token_usage_key(SESSION_ID), mapping={"total_tokens": 1000})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("exhaust", "refused_by"),
    [
        pytest.param(org_at_its_day_limit, SpendLimitReached, id="org-spend-limit"),
        pytest.param(session_at_its_token_budget, TokenBudgetReached, id="token-budget"),
    ],
)
async def test_used_up_spend_stops_the_call_before_any_request(
    provider_http, redis, exhaust, refused_by
):
    provider_http.reply = httpx.Response(200, json=DECISION_MODEL_REPLY)
    await exhaust(redis)

    with pytest.raises(refused_by):
        await ask(laya_config(), redis, token_budget=1000)

    assert provider_http.requests == []
