"""Links the bot key of a Telegram trigger node an import wrote."""

from tables.models import TelegramTriggerNode


def link_imported_bot_key(node: TelegramTriggerNode, secret_id: int) -> None:
    """Link the bot key to the saved `node`; its bot is registered once the import commits.

    A real save, so that the post_save signal sees it.
    """
    node.telegram_bot_api_key_secret_id = secret_id
    node.save(update_fields=["telegram_bot_api_key_secret"])
