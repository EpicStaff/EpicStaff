"""What one ``AgentLoop.run`` returns, and why a run failed.

A failure records what happened, not what to tell the user: the emitter that publishes the
run's result words it (``app.emitters.failure_details``).
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.constants import FAILURE_STOP_REASONS
from app.llm.failure_kinds import LlmFailureKind
from shared.litellm_environment_references import ENVIRONMENT_REFERENCE_PREFIXES
from shared.models.agent_service import TaskRunSummary, TokenUsage


class LoopTimedOut(BaseModel):
    """The run hit the agent's wall-clock limit."""

    model_config = ConfigDict(frozen=True)

    agent_name: str
    time_limit_s: float


class LlmSecretReference(BaseModel):
    """Which sealed secret of an LLM config didn't open: names only, never the value."""

    model_config = ConfigDict(frozen=True)

    config_name: str
    field_name: str


class LoopCallFailed(BaseModel):
    """The run ended because its LLM call failed, or because the call couldn't be made.

    ``kind`` is read from the exception where the loop caught it; the exception itself and
    its text are only logged. ``secret`` names the secret that didn't open, and is set
    exactly for ``LlmFailureKind.SECRET_UNREADABLE``; ``setting_name`` names the setting
    holding an environment reference and ``environment_reference_prefix`` the prefix it
    starts with, and both are set exactly for ``LlmFailureKind.ENVIRONMENT_REFERENCE``.
    """

    model_config = ConfigDict(frozen=True)

    kind: LlmFailureKind
    model_name: str
    """The model the run was calling when it failed (the fallback's, after a switch)."""
    secret: LlmSecretReference | None = None
    setting_name: str | None = None
    """The setting's name only (``api_key``, ``api_base``, ...), never its value."""
    environment_reference_prefix: str | None = None
    """The matched prefix only (one of ``ENVIRONMENT_REFERENCE_PREFIXES``), never the value."""

    @model_validator(mode="after")
    def _secret_matches_kind(self) -> LoopCallFailed:
        if (self.secret is not None) != (self.kind is LlmFailureKind.SECRET_UNREADABLE):
            raise ValueError(
                f"secret must be set exactly for an unreadable secret, got {self.kind}"
            )
        return self

    @model_validator(mode="after")
    def _setting_matches_kind(self) -> LoopCallFailed:
        if (self.setting_name is not None) != (self.kind is LlmFailureKind.ENVIRONMENT_REFERENCE):
            raise ValueError(
                f"setting_name must be set exactly for an environment reference, got {self.kind}"
            )
        return self

    @model_validator(mode="after")
    def _environment_reference_prefix_matches_kind(self) -> LoopCallFailed:
        is_environment_reference = self.kind is LlmFailureKind.ENVIRONMENT_REFERENCE
        if (self.environment_reference_prefix is not None) != is_environment_reference:
            raise ValueError(
                "environment_reference_prefix must be set exactly for an environment "
                f"reference, got {self.kind}"
            )
        # A known prefix only: anything else could be (part of) the value itself.
        if is_environment_reference and (
            self.environment_reference_prefix not in ENVIRONMENT_REFERENCE_PREFIXES
        ):
            raise ValueError("environment_reference_prefix must be a known prefix")
        return self


LoopFailure = LoopTimedOut | LoopCallFailed


class LoopResult(BaseModel):
    """Summary returned by ``AgentLoop.run`` after the tool-use cycle ends.

    Consumed by ``Emitter.on_final`` to build the outbound result envelope
    published to the run's own result stream (``agent_result_stream``).
    ``failure`` is set exactly when ``stop_reason`` is a failure (``llm_error`` /
    ``timeout``), so a failed run always says why.
    """

    model_config = ConfigDict(frozen=True)

    final_text: str | None
    tool_invocations: int
    iterations: int
    stop_reason: str
    token_usage: TokenUsage = Field(default_factory=TokenUsage)
    failure: LoopFailure | None = None
    tasks: list[TaskRunSummary] | None = None
    """Per-task summaries for ``LIST_OF_TASKS`` runs; ``None`` for ``SINGLE_TASK`` runs."""
    structured_output: Any = None
    """Validated output object when the task declared an ``output_schema``; ``None`` otherwise."""

    @model_validator(mode="after")
    def _failure_matches_stop_reason(self) -> LoopResult:
        if (self.failure is not None) != (self.stop_reason in FAILURE_STOP_REASONS):
            raise ValueError(
                f"failure must be set exactly for a failed run, got stop_reason={self.stop_reason}"
            )
        return self
