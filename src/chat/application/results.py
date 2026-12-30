from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from domain.enums import SubmitState


@dataclass(frozen=True)
class SubmitResult:
    message_id: UUID
    state: SubmitState


class ApplyOutcome(StrEnum):
    APPLIED = "applied"
    DUPLICATE = "duplicate"
    IGNORED = "ignored"


@dataclass(frozen=True)
class ApplyResult:
    """What applying a run's result did (`ConversationOrchestrator.apply_run_result`)."""

    outcome: ApplyOutcome
    # A bot conversation whose messages queued during the run still wait for their run: the
    # caller starts it (`start_queued_run`) once it has answered whoever sent the result.
    queued_conversation_id: UUID | None = None


@dataclass(frozen=True)
class EndResult:
    reply: str | None
    actions: list | None
    request_human: bool
