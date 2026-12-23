from abc import ABC, abstractmethod
from typing import Any, Literal

from dotdict import DotDict
from foundation.schemas import ErrorDetailSchema
from langgraph.errors import GraphInterrupt
from langgraph.types import StreamWriter
from loguru import logger
from models.state import State
from services.graph.custom_message_writer import CustomSessionMessageWriter
from services.graph.events import StopEvent
from services.graph.exceptions import InvalidStatePathError, PublicError, StopSession
from src.shared.bench_log import BENCH_LEVEL
from src.shared.spend import SpendLimitReached, TokenBudgetReached
from utils import map_variables_to_input, set_output_variables
from utils.node_label import display_name
from utils.state_path import split_state_path


class BaseNode(ABC):
    TYPE = "BASE"
    # How the node is named in a message to the user, e.g. `Python node "Clean data #2"`.
    LABEL = "Node"

    def __init__(
        self,
        session_id: int,
        node_name: str,
        stop_event: StopEvent,
        input_map: dict | Literal["__all__"] | None = None,
        output_variable_path: str | None = None,
        custom_session_message_writer: CustomSessionMessageWriter | None = None,
    ):
        """
        Initialize a BaseNode instance.

        Args:
            session_id (int): The unique identifier for the session.
            node_name (str): The name of the node.
            input_map (dict | None, optional): A mapping of input variables. Defaults to an empty dictionary if not provided.
            output_variable_path (str | None, optional): The path to store the output variable. Defaults to None.
        """

        self.session_id = session_id
        self.node_name = node_name
        self.input_map = input_map if input_map is not None else {}
        self.output_variable_path = output_variable_path
        self.stop_event = stop_event
        self.custom_session_message_writer = CustomSessionMessageWriter() or None

    def _calc_execution_order(self, state: State, name: str) -> int:
        """
        Calculate the number of times the node with the given name has been executed.

        Args:
            state (State): The current state.
            name (str): The name of the node.

        Returns:
            int: The number of times the node has been executed.
        """
        return state.get("execution_counts", {}).get(name, 0)

    def _display_name(self) -> str:
        return display_name(self.LABEL, self.node_name)

    def add_start_message(self, writer: StreamWriter, input_: Any, execution_order: int):
        """
        Add a start message to the graph.

        Args:
            writer (StreamWriter): A stream writer to write the message to.
            input_ (Any): The input to the node.
            execution_order (int): The order of execution of the node.
        """
        self.custom_session_message_writer.add_start_message(
            session_id=self.session_id,
            node_name=self.node_name,
            input_=input_,
            writer=writer,
            execution_order=execution_order,
            node_type=self.TYPE,
        )

    def add_finish_message(
        self,
        writer: StreamWriter,
        output: Any,
        execution_order: int,
        state: State,
        **kwargs,
    ):
        """
        Add a finish message to the graph.

        Args:
            writer (StreamWriter): A stream writer to write the message to.
            output (Any): The output of the node.
            execution_order (int): The order of execution of the node.
            state (State): The current state of the graph.
            **kwargs: Additional data to include in the finish message.

        This function creates a finish message containing the node's output,
        current state variables, and state history. It also includes any
        additional data passed as keyword arguments. The message is then
        written using the provided stream writer.
        """
        self.custom_session_message_writer.add_finish_message(
            session_id=self.session_id,
            node_name=self.node_name,
            writer=writer,
            output=output,
            execution_order=execution_order,
            state=state,
            node_type=self.TYPE,
            **kwargs,
        )

    def add_error_message(
        self,
        writer: StreamWriter,
        error: Exception | str,
        execution_order: int,
        *,
        public_error: ErrorDetailSchema | None = None,
    ):
        """
        Add an error message to the graph.

        The raw error text is logged, not streamed: the client receives
        `Node "<name>" failed.`, unless the caller supplies an already-safe item in
        `public_error` or the error is a `PublicError`, whose own code and text are
        streamed.

        Args:
            writer (StreamWriter): A stream writer to write the message to.
            error (Exception | str): The exception or error text that was raised.
            execution_order (int): The order of execution of the node.
            public_error (ErrorDetailSchema | None): Safe item to stream instead of
                the fixed fact.
        """
        if public_error is None and isinstance(error, PublicError):
            public_error = ErrorDetailSchema(code=error.code, detail=str(error))
        self.custom_session_message_writer.add_error_message(
            session_id=self.session_id,
            node_name=self.node_name,
            writer=writer,
            error=error,
            execution_order=execution_order,
            node_type=self.TYPE,
            public_error=public_error,
        )

    @abstractmethod
    async def execute(
        self, state: State, writer: StreamWriter, execution_order: int, input_: Any
    ): ...

    def resumes_from_interrupt(self) -> bool:
        """Whether this run continues a paused run of the node; it then sends no start message."""
        return False

    def get_output_variable_value(self, output: Any) -> Any:
        """Value stored at output_variable_path. Default: whole output."""
        return output

    async def run(self, state: State, writer: StreamWriter) -> State:
        """
        Run the node.

        This function will run the node and update the state with the output
        of the node. It will also write start and finish messages to the
        writer.

        Args:
            state (State): The current state of the session.
            writer (StreamWriter): A stream writer to write the messages to.

        Returns:
            State: The updated state.

        Raises:
            Exception: If there was an exception during the execution of the node.
        """
        execution_order = 0
        logger.log(
            BENCH_LEVEL,
            "bench {checkpoint}",
            checkpoint="node_start",
            session_id=self.session_id,
            node_name=self.node_name,
            node_type=type(self).__name__,
        )
        try:
            # A session resumed from a checkpoint gets its variables back as a plain dict.
            if not isinstance(state["variables"], DotDict):
                state["variables"] = DotDict(state["variables"])
            sysvars = state.get("system_variables") or {}
            execution_order = sysvars.get("execution_order", 0)
            sysvars["execution_order"] = execution_order + 1
            state["system_variables"] = sysvars
            input_ = self.get_input(state=state)
            # Rejected before execute() so a bad path costs no LLM or sandbox call.
            if self.output_variable_path is not None:
                split_state_path(self.output_variable_path)
            if not self.resumes_from_interrupt():
                self.add_start_message(
                    writer=writer, input_=input_, execution_order=execution_order
                )
            output = await self.execute(
                state=state,
                writer=writer,
                execution_order=execution_order,
                input_=input_,
            )

            output_variable_value = self.get_output_variable_value(output)
            try:
                set_output_variables(
                    state=state,
                    output_variable_path=self.output_variable_path,
                    output=output_variable_value,
                )
            # set_output_variables raises these when a segment of the path is missing or
            # can't hold the next one, e.g. an index past the end of a list.
            except (IndexError, KeyError, TypeError, AttributeError) as error:
                raise InvalidStatePathError(
                    f'Output path "{self.output_variable_path}" of {self._display_name()} '
                    "doesn't exist."
                ) from error

            self.update_state_history(
                state=state,
                type=self.TYPE,
                name=self.node_name,
                input=input_,
                output=output,
            )
            self.add_finish_message(
                writer=writer,
                output=output,
                execution_order=execution_order,
                state=state,
            )

            logger.log(
                BENCH_LEVEL,
                "bench {checkpoint}",
                checkpoint="node_end",
                session_id=self.session_id,
                node_name=self.node_name,
                node_type=type(self).__name__,
                ok=True,
            )
            return state

        except Exception as e:
            logger.log(
                BENCH_LEVEL,
                "bench {checkpoint}",
                checkpoint="node_end",
                session_id=self.session_id,
                node_name=self.node_name,
                node_type=type(self).__name__,
                ok=False,
            )
            # A stop isn't a failure, and neither is a refused LLM call: the session ends
            # as stopped, so no error card. An interrupt isn't one either: the session
            # pauses for a decision.
            if not isinstance(
                e, (StopSession, TokenBudgetReached, SpendLimitReached, GraphInterrupt)
            ):
                self.add_error_message(writer=writer, error=e, execution_order=execution_order)
            raise

    def get_input(self, state: State):
        """
        Maps input variables from state["variables"] based on self.input_map
        and returns the mapped input.
        """
        if self.input_map == "__all__":
            return state["variables"]
        return map_variables_to_input(state["variables"], self.input_map)

    def update_state_history(
        self, state: State, type: str, name: str, input: Any, output: Any, **kwargs
    ):
        """
        Update the state history with a new entry.

        Args:
            state (State): The current state containing state history and variables.
            type (str): The type of the node (e.g., "CREW", "PYTHON").
            name (str): The name of the node.
            input (Any): The input data to the node.
            output (Any): The output data from the node.
            **kwargs: Additional data to store in the state history.

        This function appends a new entry to the state's history, capturing the
        type, name, input, output, and any additional data. It deep copies the
        input, output, and additional data to ensure that the history reflects
        the state at the time of execution.
        """

        # TODO: remove completely if nothing breaks
        # variables = state["variables"]
        # state_history = state["state_history"]
        # state_history.append(
        #     {
        #         "type": type,
        #         "name": name,
        #         "additional_data": copy.deepcopy(kwargs),
        #         "input": copy.deepcopy(input),
        #         "variables": variables.deep_dump(),
        #         "output": copy.deepcopy(output),
        #     }
        # )

        # counts = state.setdefault("execution_counts", {})
        # counts[name] = counts.get(name, 0) + 1

    async def post_init(self, *args, **kwargs): ...
