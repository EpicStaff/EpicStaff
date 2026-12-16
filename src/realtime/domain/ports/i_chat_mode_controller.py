from abc import ABC, abstractmethod

from domain.models.chat_mode import ChatMode


class IChatModeController(ABC):
    @abstractmethod
    async def set_chat_mode(self, mode: ChatMode) -> bool:
        """Switch the session to `mode` and tell the browser when the mode changed.

        Returns whether the session is in `mode` afterwards: False when it cannot enter
        it, as listen mode without a transcription client to hear the wake word.
        """
