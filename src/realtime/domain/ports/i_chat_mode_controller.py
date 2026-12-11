from abc import ABC, abstractmethod

from domain.models.chat_mode import ChatMode


class IChatModeController(ABC):
    @abstractmethod
    async def set_chat_mode(self, mode: ChatMode) -> None:
        """Switch the session to `mode` and tell the browser when the mode changed."""
