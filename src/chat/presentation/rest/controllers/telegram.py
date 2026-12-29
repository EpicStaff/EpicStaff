import json
from typing import Any
from uuid import UUID

from application.orchestrators.telegram_inbound import TelegramInbound
from litestar import Controller, Request, post, status_codes

from presentation.rest.controllers.public import PUBLIC_MAX_BODY_BYTES
from presentation.rest.guards import telegram_guard


class TelegramController(Controller):
    """The webhook of a desk's Telegram bot: Telegram posts the bot's updates here.

    The guard checks the webhook secret (401) and the sender's address against Telegram's
    networks (403) before the body is read. After it, every update is answered 200, also one
    the desk does not take: Telegram sends any update again until it gets a 2xx, and holds the
    bot's later updates behind it.
    """

    path = "/chat/telegram/v1"
    tags = ("Telegram",)
    guards = [telegram_guard]
    # Telegram's updates are small; the widget's limit is far above any of them.
    request_max_body_size = PUBLIC_MAX_BODY_BYTES

    @post(
        path="/bindings/{binding_id:uuid}/updates",
        status_code=status_codes.HTTP_200_OK,
        summary="Receive an update of the desk's Telegram bot",
    )
    async def update(
        self, binding_id: UUID, request: Request, telegram_inbound: TelegramInbound
    ) -> dict[str, Any]:
        """Answer `{}`, or a Bot API call Telegram makes on the bot's behalf (a webhook reply)."""
        try:
            update = json.loads(await request.body())
        except ValueError:
            # Not Telegram's: it posts JSON objects only. Answered 200 like any other update.
            update = None
        return await telegram_inbound.handle(binding_id, update)
