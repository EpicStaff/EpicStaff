"""The Human approval contract between django_app and crew: pause, decision and resume."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# How crew serializes a LangGraph checkpoint for Django to store. Crew refuses to resume
# from a checkpoint in any other format.
CHECKPOINT_FORMAT = "langgraph-jsonplus/1"


class DecidedBy(BaseModel):
    """Who decided: a member in the app, or the system on a timeout (`user_id` None)."""

    kind: Literal["member", "system"]
    user_id: int | None = None

    model_config = ConfigDict(from_attributes=True)


class Decision(BaseModel):
    """The outcome of an approval request, as Django resumes the paused node with it.

    `answer` follows the node's form: `True` for approved and `False` for rejected, the
    chosen options as a list in the options' order (one item when one answer is allowed)
    or the text for `answered`, None for a timeout. `decided_by_display` is filled by
    Django, so crew can write its `approval_decided` message without looking anything up.

    `other_option_selected` is set only on a request that offers an "Other" option: True
    when the approver typed their own answer (then `answer` is a one-item list holding that
    text), False when they picked listed options. It is None on any other request.
    """

    decision: Literal["approved", "rejected", "answered", "timeout"]
    answer: bool | str | list[str] | None = None
    other_option_selected: bool | None = None
    comment: str | None = None
    decided_by: DecidedBy
    decided_by_display: str
    decided_at: datetime

    model_config = ConfigDict(from_attributes=True)


class CrewEnvelope(BaseModel):
    """Run state crew keeps outside the LangGraph checkpoint, carried across a pause.

    The session's token total is not here: it lives in the spend ledger's Redis hash, which
    Django restores before a resume.
    """

    remembered_outputs: list[str] = []

    model_config = ConfigDict(from_attributes=True)


class ResumeData(BaseModel):
    """What crew needs to continue a paused session: the checkpoint and the decision."""

    checkpoint: str  # base64
    checkpoint_format: str
    decision: Decision
    envelope: CrewEnvelope

    model_config = ConfigDict(from_attributes=True)


class PauseRequest(BaseModel):
    """The body crew POSTs to `internal/sessions/<session_id>/pause/` when a session pauses.

    `interrupt_id` is the id LangGraph gives the interrupt; Django keys a retried pause on it.
    """

    # The lengths are those of Django's columns.
    interrupt_id: str = Field(max_length=255)
    node_id: int
    message: str
    checkpoint: str  # base64
    checkpoint_format: str = Field(max_length=64)
    langgraph_version: str = Field(max_length=64)
    envelope: CrewEnvelope

    model_config = ConfigDict(from_attributes=True)
