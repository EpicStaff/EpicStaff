"""What crew shows for a failed run: one stable code and fact per failure."""

import pytest
from foundation.schemas import ErrorDetailSchema

from app.emitters.failure_details import loop_failure_detail, run_error_detail
from app.exceptions import AgentServiceError, LoopFailedError
from app.llm.failure_kinds import LlmFailureKind
from app.loop.result import LlmSecretReference, LoopCallFailed, LoopTimedOut

AGENT_FAILED = ErrorDetailSchema(code="agent_failed", detail="The agent failed.")
UNREADABLE_KEY = LoopCallFailed(
    kind=LlmFailureKind.SECRET_UNREADABLE,
    model_name="gpt-4o",
    secret=LlmSecretReference(config_name="Main LLM", field_name="api_key"),
)


def _call_failed(kind: LlmFailureKind) -> LoopCallFailed:
    return LoopCallFailed(kind=kind, model_name="gpt-4o")


def test_an_llm_failure_kind_reads_as_its_code_and_fact():
    assert loop_failure_detail(_call_failed(LlmFailureKind.AUTH)) == ErrorDetailSchema(
        code="llm_auth", detail='The provider rejected the API key for model "gpt-4o".'
    )


def test_an_llm_failure_of_an_unknown_kind_reads_as_the_agent_failing():
    assert loop_failure_detail(_call_failed(LlmFailureKind.UNKNOWN)) == AGENT_FAILED


@pytest.mark.parametrize(
    "kind",
    [
        kind
        for kind in LlmFailureKind
        # One needs the secret it couldn't read; the other reads as the agent failing.
        if kind not in {LlmFailureKind.SECRET_UNREADABLE, LlmFailureKind.UNKNOWN}
    ],
)
def test_every_llm_failure_kind_has_a_fact_of_its_own_naming_the_model(kind):
    detail = loop_failure_detail(_call_failed(kind))

    assert detail.code != AGENT_FAILED.code
    assert '"gpt-4o"' in detail.detail


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (
            UNREADABLE_KEY,
            ErrorDetailSchema(
                code="llm_secret_unreadable",
                detail='LLM config "Main LLM": api_key could not be decrypted.',
            ),
        ),
        (
            LoopTimedOut(agent_name="researcher", time_limit_s=0.05),
            ErrorDetailSchema(
                code="agent_timeout",
                detail="Agent \"researcher\" didn't finish within 0.05 seconds.",
            ),
        ),
    ],
    ids=["unreadable-secret", "timed-out"],
)
def test_a_loop_failure_reads_as_its_code_and_fact(failure, expected):
    assert loop_failure_detail(failure) == expected


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (
            LoopFailedError("loop failed", _call_failed(LlmFailureKind.AUTH)),
            ErrorDetailSchema(
                code="llm_auth", detail='The provider rejected the API key for model "gpt-4o".'
            ),
        ),
        (RuntimeError("connection refused at internal-host:5432"), AGENT_FAILED),
        # The parent class of LoopFailedError has no fact of its own.
        (AgentServiceError("LIST_OF_TASKS payload missing 'tasks'"), AGENT_FAILED),
    ],
    ids=["failed-loop", "runtime-error", "service-error"],
)
def test_an_error_that_ended_a_run_reads_as_its_code_and_fact(error, expected):
    assert run_error_detail(error) == expected


def test_an_unreadable_secret_must_name_the_secret():
    with pytest.raises(ValueError):
        LoopCallFailed(kind=LlmFailureKind.SECRET_UNREADABLE, model_name="gpt-4o")
