from uuid import UUID

from application.orchestrators.conversation import ConversationOrchestrator, PublicLimits
from litestar import Controller, Request, post, status_codes

from presentation.rest.controllers.public import PUBLIC_MAX_BODY_BYTES
from presentation.rest.error_handlers import body_validation_error
from presentation.rest.guards import bot_key_guard
from presentation.rest.schemas import server as schemas
from presentation.rest.schemas.public import oversized_objects


class ServerController(Controller):
    """The bot API: a desk's own bot posts its users' messages with the desk's bot key.

    Every route checks, in order, the key (401), the caller's address against the desk's
    allowed senders (403) and the desk's state (410, 503), all before the body is read; then
    the body (400, 413).
    """

    path = "/chat/server/v1"
    tags = ("Bot API",)
    guards = [bot_key_guard]
    # The same limit as the widget's: a bot's message carries what a widget's does.
    request_max_body_size = PUBLIC_MAX_BODY_BYTES

    @post(
        path="/bindings/{binding_id:uuid}/messages",
        status_code=status_codes.HTTP_202_ACCEPTED,
        summary="Send a user's message",
    )
    async def send(
        self,
        binding_id: UUID,
        data: schemas.BotMessageInput,
        request: Request,
        conversations: ConversationOrchestrator,
        public_limits: PublicLimits,
    ) -> schemas.BotMessageOutput:
        if errors := oversized_objects(
            public_limits, action=data.action, chat_extra_data=data.chat_extra_data
        ):
            raise body_validation_error(request, errors)
        conversation_id, result = await conversations.submit_from_bot(
            binding_id,
            data.chat_user_id,
            data.content,
            action=data.action,
            chat_extra_data=data.chat_extra_data,
        )
        return schemas.BotMessageOutput(
            conversation_id=conversation_id, message_id=result.message_id, state=result.state.value
        )

    @post(
        path="/bindings/{binding_id:uuid}/conversations/end",
        status_code=status_codes.HTTP_200_OK,
        summary="Close a user's open conversation: they start over",
    )
    async def end(
        self, binding_id: UUID, data: schemas.BotEndInput, conversations: ConversationOrchestrator
    ) -> schemas.BotEndOutput:
        return schemas.BotEndOutput(
            conversation_id=await conversations.end_from_bot(binding_id, data.chat_user_id)
        )
