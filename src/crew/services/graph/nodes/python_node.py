import json
from typing import Any

from foundation.schemas import ErrorDetailSchema
from langgraph.types import StreamWriter
from models.graph_models import GraphMessage, PythonMessageData
from models.state import State
from services.graph.events import StopEvent
from services.graph.exceptions import ReturnCodeError, SandboxRunError
from services.graph.nodes.base_node import BaseNode
from services.run_python_code_service import (
    RunPythonCodeService,
    build_state_globals,
    raise_for_failed_run,
    streamed_execution_data,
)
from src.shared.models import PythonCodeData
from src.shared.models.storage_scope import StorageCredentials
from src.shared.sandbox_answers import sandbox_failure


class PythonNode(BaseNode):
    TYPE = "PYTHON"
    LABEL = "Python node"

    def __init__(
        self,
        session_id: int,
        node_name: str,
        stop_event: StopEvent,
        input_map: dict,
        output_variable_path: str,
        python_code_executor_service: RunPythonCodeService,
        python_code_data: PythonCodeData,
        storage_credentials: StorageCredentials | None = None,
    ):
        super().__init__(
            session_id=session_id,
            node_name=node_name,
            stop_event=stop_event,
            input_map=input_map,
            output_variable_path=output_variable_path,
        )
        self.python_code_executor_service = python_code_executor_service
        self.python_code_data = python_code_data
        self.code_reads_state = "state" in python_code_data.code
        self.storage_credentials = storage_credentials

    async def execute(self, state: State, writer: StreamWriter, execution_order: int, input_: Any):
        self.custom_session_message_writer.add_custom_message(
            session_id=self.session_id,
            node_name=self.node_name,
            writer=writer,
            execution_order=execution_order,
            message_data={
                "message_type": "python_stream",
                "text": f"Executing '{self.node_name}'...",
                "is_final": False,
            },
        )

        additional_global_kwargs = build_state_globals(state) if self.code_reads_state else {}
        python_code_execution_data = await self.python_code_executor_service.run_code(
            self.python_code_data,
            input_,
            additional_global_kwargs=additional_global_kwargs,
            stop_event=self.stop_event,
            storage_credentials=self.storage_credentials,
        )

        return self.read_execution_data(python_code_execution_data, writer, execution_order)

    def read_execution_data(
        self, python_code_execution_data: dict, writer: StreamWriter, execution_order: int
    ) -> Any:
        return read_execution_data(self, python_code_execution_data, writer, execution_order)


def read_execution_data(
    node: BaseNode, python_code_execution_data: dict, writer: StreamWriter, execution_order: int
) -> Any:
    """Stream a code run's execution data as `node`'s and return the code's result.

    Raises:
        SandboxRunError: The sandbox couldn't run the code; carries the sandbox's own
            code and detail.
        ReturnCodeError: The code exited non-zero; carries the code's stderr.
    """
    failure = sandbox_failure(python_code_execution_data)
    write_python_message(node, python_code_execution_data, failure, writer, execution_order)
    raise_for_failed_run(
        python_code_execution_data,
        failure,
        SandboxRunError,
        returncode_error_class=ReturnCodeError,
    )

    return json.loads(python_code_execution_data["result_data"])


def write_python_message(
    node: BaseNode,
    python_code_execution_data: dict,
    failure: ErrorDetailSchema | None,
    writer: StreamWriter,
    execution_order: int,
) -> None:
    """Stream a code run's execution data, with `failure` shown in its stderr, as `node`'s."""
    python_message_data = PythonMessageData(
        python_code_execution_data=streamed_execution_data(python_code_execution_data, failure),
    )
    graph_message = GraphMessage(
        session_id=node.session_id,
        name=node.node_name,
        execution_order=execution_order,
        message_data=python_message_data,
    )
    writer(graph_message)
