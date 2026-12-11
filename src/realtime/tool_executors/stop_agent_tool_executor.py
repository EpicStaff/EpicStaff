from domain.models.chat_mode import ChatMode
from domain.models.realtime_tool import RealtimeTool, ToolParameters
from domain.ports.i_chat_mode_controller import IChatModeController

from .base_tool_executor import BaseToolExecutor

STOP_TOOL_FALLBACK_DESCRIPTION = "Call this when the user asks you to stop listening."
# The tool result is what the model learns about the call, so it says whether the
# agent really went back to waiting for its wake word.
STOP_TOOL_STOPPED_RESULT = "Stopped: you are now waiting for the wake word."
# Stated as a fact, not an instruction: tool results are wrapped as untrusted content,
# and the model is told never to follow directives found inside them.
STOP_TOOL_NOT_STOPPED_RESULT = (
    "Not stopped: stopping is not available in this session, so the agent keeps "
    "listening and answering."
)


class StopAgentToolExecutor(BaseToolExecutor):
    def __init__(
        self,
        stop_prompt: str | None,
        chat_mode_controller: IChatModeController,
    ):
        super().__init__(tool_name="stop_agent_tool")
        self.stop_prompt = stop_prompt
        self.chat_mode_controller = chat_mode_controller
        self._realtime_model = self._gen_knowledge_realtime_tool_model()

    async def execute(self, **kwargs) -> str:
        """Put the session back to waiting for its wake word and say whether it did.

        The controller refuses listen mode once nothing can hear the wake word (the
        transcription session was lost for good); the result then tells the model the
        agent is still listening, so it does not claim to have stopped.
        """
        if await self.chat_mode_controller.set_chat_mode(ChatMode.LISTEN):
            return STOP_TOOL_STOPPED_RESULT
        return STOP_TOOL_NOT_STOPPED_RESULT

    def _gen_knowledge_realtime_tool_model(self) -> RealtimeTool:
        tool_parameters = ToolParameters(
            properties={},
            required=[],
        )
        tool = RealtimeTool(
            name=self.tool_name,
            parameters=tool_parameters,
        )
        # An empty stop prompt would leave the model a tool with no hint of when to call it.
        tool.description = self.stop_prompt or STOP_TOOL_FALLBACK_DESCRIPTION
        return tool

    async def get_realtime_tool_model(self) -> RealtimeTool:
        return self._realtime_model
