from typing import Any

from langgraph.types import StreamWriter
from models.state import State
from services.agent_task_service import AgentTaskService, raise_if_llm_call_refused
from services.graph.events import StopEvent
from services.graph.exceptions import NodeConfigurationError
from services.graph.nodes.agent_output_variable import agent_output_variable_value
from services.graph.nodes.agent_stream_events import AgentStreamEventForwarder
from services.graph.nodes.base_node import BaseNode
from services.graph.nodes.instruction_render import render_instructions
from services.graph.remembered_outputs import RememberedOutputsStore
from src.shared.models import TaskNodeData
from src.shared.models.storage_scope import StorageCredentials
from src.shared.prior_task_outputs import format_prior_task_outputs


class TaskNode(BaseNode):
    TYPE = "TASK"
    LABEL = "Task node"

    def __init__(
        self,
        session_id: int,
        node_name: str,
        stop_event: StopEvent,
        task_node_data: TaskNodeData,
        agent_task_service: AgentTaskService,
        remembered_outputs_store: RememberedOutputsStore,
        storage_credentials: StorageCredentials | None = None,
        token_budget: int | None = None,
    ):
        super().__init__(
            session_id=session_id,
            node_name=node_name,
            stop_event=stop_event,
            input_map=task_node_data.input_map or None,
            output_variable_path=task_node_data.output_variable_path,
        )
        self.task_node_data = task_node_data
        self.agent_task_service = agent_task_service
        self.remembered_outputs_store = remembered_outputs_store
        self.storage_credentials = storage_credentials
        self.token_budget = token_budget

    def get_output_variable_value(self, output: Any) -> Any:
        return agent_output_variable_value(output)

    async def execute(self, state: State, writer: StreamWriter, execution_order: int, input_: Any):
        agent_definition = self.task_node_data.agent_definition
        if agent_definition is None:
            raise NodeConfigurationError(f"{self._display_name()} has no agent chosen.")
        if agent_definition.llm is None:
            raise NodeConfigurationError(
                f'Agent "{agent_definition.name}" in {self._display_name()} has no LLM.'
            )

        rendered_instructions = render_instructions(self.task_node_data.instructions, input_)
        remembered = await self.remembered_outputs_store.fetch_all(self.session_id)
        preamble = format_prior_task_outputs(remembered)
        task_node_data = self.task_node_data.model_copy(
            update={"instructions": preamble + rendered_instructions}
        )

        on_agent_event = AgentStreamEventForwarder(
            custom_session_message_writer=self.custom_session_message_writer,
            session_id=self.session_id,
            node_name=self.node_name,
            writer=writer,
            execution_order=execution_order,
            stream_message_type="task_node_stream",
            agent_id=agent_definition.id,
        )
        if agent_definition.fallback_llm_warning:
            on_agent_event.forward_fallback_skipped(agent_definition.fallback_llm_warning)

        result = await self.agent_task_service.run_task(
            task_node_data,
            self.stop_event,
            on_event=on_agent_event,
            storage_credentials=self.storage_credentials,
        )
        raise_if_llm_call_refused(result, self.token_budget)

        final_text = result.get("final_text")
        if self.task_node_data.remember_output and final_text:
            await self.remembered_outputs_store.store(self.session_id, self.node_name, final_text)

        return {
            "message": final_text,
            "structured_output": result.get("structured_output"),
            "token_usage": result.get("token_usage") or {},
            "stop_reason": result.get("stop_reason"),
            "iterations": result.get("iterations"),
            "tool_invocations": result.get("tool_invocations"),
        }
