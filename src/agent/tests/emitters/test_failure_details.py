"""What crew shows for a failed run: one stable code and fact per failure."""

import pytest
from foundation.schemas import ErrorDetailSchema

from app.emitters.failure_details import loop_failure_detail, run_error_detail
from app.exceptions import AgentServiceError, InvalidOutputSchemaError, LoopFailedError
from app.llm.failure_kinds import LlmFailureKind
from app.loop.result import LlmSecretReference, LoopCallFailed, LoopTimedOut

AGENT_FAILED = ErrorDetailSchema(code="agent_failed", detail="The agent failed.")
UNREADABLE_KEY = LoopCallFailed(
    kind=LlmFailureKind.SECRET_UNREADABLE,
    model_name="gpt-4o",
    secret=LlmSecretReference(config_name="Main LLM", field_name="api_key"),
)
ENVIRONMENT_REFERENCE_SETTING = LoopCallFailed(
    kind=LlmFailureKind.ENVIRONMENT_REFERENCE,
    model_name="gpt-4o",
    setting_name="api_base",
    environment_reference_prefix="os.environ/",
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
        # Two need the secret or setting they name; the last reads as the agent failing.
        if kind
        not in {
            LlmFailureKind.SECRET_UNREADABLE,
            LlmFailureKind.ENVIRONMENT_REFERENCE,
            LlmFailureKind.UNKNOWN,
        }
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
        # The user has to fix their own output_schema, so they are told what is wrong with it.
        (
            InvalidOutputSchemaError("some schema message"),
            ErrorDetailSchema(code="output_schema_unusable", detail="some schema message"),
        ),
    ],
    ids=["failed-loop", "runtime-error", "service-error", "unusable-output-schema"],
)
def test_an_error_that_ended_a_run_reads_as_its_code_and_fact(error, expected):
    assert run_error_detail(error) == expected


def test_an_environment_reference_names_the_setting_and_the_model():
    detail = loop_failure_detail(ENVIRONMENT_REFERENCE_SETTING)

    assert detail.code == "llm_setting_not_accepted"
    assert '"api_base"' in detail.detail
    assert '"gpt-4o"' in detail.detail


@pytest.mark.parametrize(
    ("kind", "cause"),
    [
        (LlmFailureKind.SECRET_UNREADABLE, {}),
        (LlmFailureKind.ENVIRONMENT_REFERENCE, {}),
        (LlmFailureKind.ENVIRONMENT_REFERENCE, {"environment_reference_prefix": "os.environ/"}),
        (LlmFailureKind.ENVIRONMENT_REFERENCE, {"setting_name": "api_base"}),
        # Only a known prefix is kept: anything longer could carry the value itself.
        (
            LlmFailureKind.ENVIRONMENT_REFERENCE,
            {"setting_name": "api_base", "environment_reference_prefix": "os.environ/SECRET"},
        ),
    ],
    ids=[
        "unreadable-secret-without-the-secret",
        "environment-reference-without-setting-or-prefix",
        "environment-reference-without-the-setting",
        "environment-reference-without-the-prefix",
        "environment-reference-with-an-unknown-prefix",
    ],
)
def test_a_failure_kind_that_names_its_cause_cannot_be_recorded_without_it(kind, cause):
    with pytest.raises(ValueError):
        LoopCallFailed(kind=kind, model_name="gpt-4o", **cause)


@pytest.mark.parametrize(
    "cause",
    [{"setting_name": "api_base"}, {"environment_reference_prefix": "os.environ/"}],
    ids=["setting-name", "prefix"],
)
def test_only_an_environment_reference_carries_a_setting_name_and_prefix(cause):
    with pytest.raises(ValueError):
        LoopCallFailed(kind=LlmFailureKind.AUTH, model_name="gpt-4o", **cause)
