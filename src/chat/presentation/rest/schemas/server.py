"""The bot API's bodies: a desk's own bot speaking for its users."""

from typing import Annotated
from uuid import UUID

from application.tokens import SUBJECT_MAX_LENGTH, unstorable_subject
from pydantic import AfterValidator, Field

from presentation.rest.schemas.base import BaseSchema, NulFreeStr
from presentation.rest.schemas.public import EXTRA_DATA_DESCRIPTION, ActionObject, ExtraDataObject


def _storable_user_id(value: str) -> str:
    # The conversation's subject, held to the rules a signed widget customer's `sub` is.
    if problem := unstorable_subject(value):
        raise ValueError(f"chat_user_id {problem}")
    return value


ChatUserId = Annotated[
    str,
    Field(
        min_length=1,
        max_length=SUBJECT_MAX_LENGTH,
        description="Your user's own id, as your bot knows them (e.g. a Telegram chat id). One "
        "open conversation per desk and user; the flow gets it as `chat_user_id`.",
    ),
    AfterValidator(_storable_user_id),
]


class BotMessageInput(BaseSchema):
    """One message of a bot's user.

    The desk's length limit is enforced by the orchestrator (413), the byte limits of the
    objects by `oversized_objects`, and the body size by ServerController.
    """

    chat_user_id: ChatUserId
    content: NulFreeStr = Field(
        default="", description="The user's text; empty only with an `action`."
    )
    action: ActionObject | None = Field(
        default=None,
        description=(
            "The action (button) the user picked, as the flow offered it in `actions`; the flow "
            "gets it as `action`. Untrusted: the service doesn't check it against the offered "
            "actions, so the flow must validate it before acting on it."
        ),
    )
    chat_extra_data: ExtraDataObject | None = Field(
        default=None, description=EXTRA_DATA_DESCRIPTION
    )


class BotMessageOutput(BaseSchema):
    conversation_id: UUID
    message_id: UUID
    state: str = Field(
        description="processing; queued (a run is in flight: the run after it answers this "
        "message, with the others queued before it in its history); forwarded_to_operator; "
        "budget_exhausted; or stopped."
    )


class BotEndInput(BaseSchema):
    chat_user_id: ChatUserId


class BotEndOutput(BaseSchema):
    conversation_id: UUID | None = Field(
        description="The conversation that was closed; null when the user had none open."
    )
