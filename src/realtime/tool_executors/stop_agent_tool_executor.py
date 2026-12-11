from domain.models.chat_mode import ChatMode
from domain.models.realtime_tool import RealtimeTool, ToolParameters
from domain.ports.i_chat_mode_controller import IChatModeController

from .base_tool_executor import BaseToolExecutor

STOP_TOOL_FALLBACK_DESCRIPTION = "Call this when the user asks you to stop listening."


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

    async def execute(self, **kwargs) -> list[str]:
        await self.chat_mode_controller.set_chat_mode(ChatMode.LISTEN)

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
