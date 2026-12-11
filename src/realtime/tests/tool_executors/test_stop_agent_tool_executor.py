import pytest

from domain.models.chat_mode import ChatMode
from tool_executors.stop_agent_tool_executor import (
    STOP_TOOL_NOT_STOPPED_RESULT,
    STOP_TOOL_STOPPED_RESULT,
    StopAgentToolExecutor,
)


class RecordingModeController:
    def __init__(self, enters_mode: bool = True):
        self.modes: list[ChatMode] = []
        self.enters_mode = enters_mode

    async def set_chat_mode(self, mode: ChatMode) -> bool:
        self.modes.append(mode)
        return self.enters_mode


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("enters_listen", "expected_result"),
    [(True, STOP_TOOL_STOPPED_RESULT), (False, STOP_TOOL_NOT_STOPPED_RESULT)],
    ids=["listen-entered", "listen-refused"],
)
async def test_calling_the_tool_asks_for_listen_and_tells_the_model_whether_it_stopped(
    enters_listen, expected_result
):
    controller = RecordingModeController(enters_mode=enters_listen)

    result = await StopAgentToolExecutor(stop_prompt="stop", chat_mode_controller=controller).execute()

    assert (controller.modes, result) == ([ChatMode.LISTEN], expected_result)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stop_prompt", "description"),
    [("Say goodbye to stop the agent", "Say goodbye to stop the agent"), ("x" * 1025, "x" * 1021 + "...")],
    ids=["short", "over-provider-limit"],
)
async def test_tool_is_offered_with_the_stop_prompt_as_its_description(stop_prompt, description):
    executor = StopAgentToolExecutor(stop_prompt=stop_prompt, chat_mode_controller=RecordingModeController())

    tool = await executor.get_realtime_tool_model()

    assert (tool.name, tool.description) == ("stop_agent_tool", description)
    assert (tool.parameters.properties, tool.parameters.required) == ({}, [])
