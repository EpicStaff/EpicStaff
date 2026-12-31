"""Links the bot key of a Telegram trigger node an import wrote.

Saving a node registers its bot with Telegram at once. An import writes its nodes inside
one transaction, so its bots wait for the commit: a rolled-back import, and a paste, whose
nodes always are, must call nothing. Imports only models, so signals can use it.
"""

from tables.models import TelegramTriggerNode

_REGISTERS_AFTER_COMMIT_ATTRIBUTE = "_registers_bot_after_commit"


def link_imported_bot_key(node: TelegramTriggerNode, secret_id: int) -> None:
    """Link the bot key to the saved `node`; its bot is registered once the import commits.

    A real save, so that the post_save signal sees it.
    """
    node.telegram_bot_api_key_secret_id = secret_id
    setattr(node, _REGISTERS_AFTER_COMMIT_ATTRIBUTE, True)
    node.save(update_fields=["telegram_bot_api_key_secret"])


def registers_after_commit(node: TelegramTriggerNode) -> bool:
    return getattr(node, _REGISTERS_AFTER_COMMIT_ATTRIBUTE, False)
