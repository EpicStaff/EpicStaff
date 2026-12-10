"""A loop result says why a run failed exactly when the run failed."""

import pytest
from pydantic import ValidationError

from app.llm.failure_kinds import LlmFailureKind
from app.loop.result import LoopCallFailed, LoopResult, LoopTimedOut

CALL_FAILED = LoopCallFailed(kind=LlmFailureKind.AUTH, model_name="gpt-4o")
TIMED_OUT = LoopTimedOut(agent_name="researcher", time_limit_s=60)


def _result(stop_reason: str, failure) -> LoopResult:
    return LoopResult(
        final_text=None, tool_invocations=0, iterations=1, stop_reason=stop_reason, failure=failure
    )


@pytest.mark.parametrize(
    ("stop_reason", "failure"),
    [
        ("completed", None),
        ("max_iter_reached", None),
        ("llm_error", CALL_FAILED),
        ("timeout", TIMED_OUT),
    ],
)
def test_a_failure_goes_with_a_failed_stop_reason(stop_reason, failure):
    assert _result(stop_reason, failure).failure == failure


@pytest.mark.parametrize(
    ("stop_reason", "failure"),
    [
        ("llm_error", None),
        ("timeout", None),
        ("completed", CALL_FAILED),
        ("schema_satisfied", TIMED_OUT),
    ],
    ids=["llm-error-without-why", "timeout-without-why", "completed-with-failure", "satisfied-with-failure"],
)
def test_a_failure_and_its_stop_reason_cannot_disagree(stop_reason, failure):
    with pytest.raises(ValidationError):
        _result(stop_reason, failure)
