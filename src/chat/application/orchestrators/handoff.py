from common.utils import utcnow
from domain.enums import Mode
from domain.models import Binding, Conversation

from application.orchestrators.events import Emitter


def can_hand_off(conversation: Conversation, binding: Binding) -> bool:
    """Whether `hand_off` would move this conversation to a person: the binding allows it and the
    conversation is open, with the bot."""
    return binding.handoff_enabled and conversation.is_open and conversation.mode == Mode.BOT


async def hand_off(
    emitter: Emitter, conversation: Conversation, binding: Binding, reason: str
) -> bool:
    """bot → awaiting_human when `can_hand_off` allows it. The caller saves the conversation."""
    if not can_hand_off(conversation, binding):
        return False
    conversation.change_mode(Mode.AWAITING_HUMAN, utcnow())
    conversation.handoff_reason = reason
    conversation.late_reply_run_id = None
    await emitter.conversation(conversation, "mode.changed", {"mode": Mode.AWAITING_HUMAN.value})
    return True
