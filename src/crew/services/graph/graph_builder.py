from clients.key_value import KeyValueClient
from clients.subflow_dispatch import SubflowDispatchClient
from foundation.cryptographer import AbstractCryptographer
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import StreamWriter
from models.state import State
from services.agent_task_service import AgentTaskService
from services.graph.events import StopEvent
from services.graph.nodes import (
    AudioTranscriptionNode,
    BaseNode,
    EndNode,
    FileContentExtractorNode,
    KeyValueNode,
    KnowledgeNode,
    PythonNode,
)
from services.graph.nodes.agent_node import AgentNode
from services.graph.nodes.human_approval_node import HumanApprovalNode, PendingResume
from services.graph.nodes.schedule_trigger_node import ScheduleTriggerNode
from services.graph.nodes.task_node import TaskNode
from services.graph.nodes.telegram_trigger_node import TelegramTriggerNode
from services.graph.nodes.webhook_trigger_node import WebhookTriggerNode
from services.graph.remembered_outputs import RememberedOutputsStore
from services.graph.storage_credentials_picker import storage_credentials_for
from services.graph.subgraphs.decision_table_node import (
    DecisionTableNodeSubgraph,
)
from services.graph.subgraphs.subgraph_node import SubGraphNode
from services.knowledge_search_service import KnowledgeSearchService
from services.redis_service import RedisService
from services.run_python_code_service import RunPythonCodeService
from src.crew.services.graph.subgraphs.classification_decision_table_node import (
    ClassificationDecisionTableNodeSubgraph,
)
from src.shared.models import (
    ClassificationDecisionTableNodeData,
    DecisionTableNodeData,
    HumanApprovalNodeData,
    SessionData,
    SubGraphData,
)
from src.shared.models.storage_scope import FILE_NODE_STORAGE_GRANT, StorageCredentials


class SessionGraphBuilder:
    def __init__(
        self,
        session_id: int,
        redis_service: RedisService,
        python_code_executor_service: RunPythonCodeService,
        knowledge_search_service: KnowledgeSearchService,
        stop_event: StopEvent,
        secrets_cryptographer: AbstractCryptographer,
        agent_task_service: AgentTaskService | None = None,
        key_value_client: KeyValueClient | None = None,
        subflow_dispatch_client: SubflowDispatchClient | None = None,
        resumed_checkpointer: InMemorySaver | None = None,
        token_budget: int | None = None,
    ):
        """
        Initializes the SessionGraphBuilder with the required services and session details.

        Args:
            session_id (int): The unique identifier for the session.
            redis_service (RedisService): The service responsible for Redis operations.
            python_code_executor_service (RunPythonCodeService): The service responsible for executing Python code.
            secrets_cryptographer (AbstractCryptographer): Decrypts the transport-sealed secrets of
                the nodes that call an LLM from crew itself (Classification Decision Table prompts).
            agent_task_service (AgentTaskService | None): The service responsible for delegating TaskNode
                execution to the agent microservice. Required if the graph schema contains task nodes.
            key_value_client (KeyValueClient | None): The client used by KeyValueNode to read/write/delete
                key-value table entries. Required if the graph schema contains Key-Value nodes.
            subflow_dispatch_client (SubflowDispatchClient | None): The client a Subflow node
                uses to start its child flow as a separate session instead of waiting for it.
            resumed_checkpointer (InMemorySaver | None): A resumed session's checkpoint, loaded
                by the caller with `load_checkpoint`. Required when the session data has `resume`.
            token_budget (int | None): The session's resolved token budget, checked before every
                LLM call crew makes itself (Classification Decision Table prompts). None means no budget.
        """

        self.session_id = session_id
        self.redis_service = redis_service
        self.python_code_executor_service = python_code_executor_service
        self.knowledge_search_service = knowledge_search_service
        self.agent_task_service = agent_task_service
        self.key_value_client = key_value_client
        self.subflow_dispatch_client = subflow_dispatch_client
        self.resumed_checkpointer = resumed_checkpointer
        self.secrets_cryptographer = secrets_cryptographer
        self.token_budget = token_budget
        self.remembered_outputs_store = RememberedOutputsStore(redis_service=redis_service)

        self._graph_builder = StateGraph(State)
        self._end_node_result: dict | None = {}
        self.stop_event = stop_event

    def add_edge(self, start_key: str, end_key: str):
        self._graph_builder.add_edge(start_key, end_key)

    def set_entrypoint(self, node_name: str):
        self._graph_builder.set_entry_point(node_name)

    def add_node(self, node: BaseNode):
        async def inner(state: State, writer: StreamWriter):
            return await node.run(state, writer)

        self._graph_builder.add_node(node.node_name, inner)

    def add_decision_table_node(
        self,
        decision_table_node_data: DecisionTableNodeData,
        storage_credentials: StorageCredentials | None = None,
        org_id: int | None = None,
    ) -> str:
        """
        Adds a decision table node to the graph builder.
        Args:
            decision_table_node_data (DecisionTableNodeData): The data for the decision table node.
        Returns:
            str: Subgraph
        """
        subgraph_builder = StateGraph(State)
        builder = DecisionTableNodeSubgraph(
            session_id=self.session_id,
            decision_table_node_data=decision_table_node_data,
            graph_builder=subgraph_builder,
            stop_event=self.stop_event,
            run_code_execution_service=self.python_code_executor_service,
            storage_credentials=storage_credentials,
            redis_service=self.redis_service,
            org_id=org_id,
        )
        subgraph: CompiledStateGraph = builder.build()

        self._graph_builder.add_node(decision_table_node_data.node_name, subgraph)

        async def condition(state: State, writer: StreamWriter):
            decision_node_variables = state["system_variables"]["nodes"][builder.node_name]
            return decision_node_variables["result_node"]

        self._graph_builder.add_conditional_edges(decision_table_node_data.node_name, condition)

    def add_classification_decision_table_node(
        self,
        node_data: ClassificationDecisionTableNodeData,
        storage_credentials: StorageCredentials | None = None,
        storage_credentials_by_grant: dict[str, StorageCredentials] | None = None,
        graph_id: int | None = None,
        org_id: int | None = None,
    ) -> str:
        subgraph_builder = StateGraph(State)
        builder = ClassificationDecisionTableNodeSubgraph(
            session_id=self.session_id,
            node_data=node_data,
            graph_builder=subgraph_builder,
            stop_event=self.stop_event,
            secrets_cryptographer=self.secrets_cryptographer,
            redis_service=self.redis_service,
            storage_credentials=storage_credentials,
            storage_credentials_by_grant=storage_credentials_by_grant or {},
            graph_id=graph_id,
            org_id=org_id,
            token_budget=self.token_budget,
        )
        subgraph: CompiledStateGraph = builder.build()

        self._graph_builder.add_node(node_data.node_name, subgraph)

        default_next_node = node_data.default_next_node

        async def condition(
            state: State,
            writer: StreamWriter,
            _default_next_node: str | None = default_next_node,
        ):
            result_node = state["system_variables"]["nodes"][builder.node_name]["result_node"]
            return result_node or _default_next_node

        self._graph_builder.add_conditional_edges(node_data.node_name, condition)

    def add_human_approval_node(
        self, node_data: HumanApprovalNodeData, pending_resume: PendingResume
    ) -> None:
        """Add the node and its route: the outcome's next node, or END when it has none."""
        self.add_node(
            HumanApprovalNode(
                session_id=self.session_id,
                stop_event=self.stop_event,
                node_data=node_data,
                pending_resume=pending_resume,
            )
        )
        node_name = node_data.node_name

        async def condition(state: State, writer: StreamWriter):
            return state["system_variables"]["nodes"][node_name]["result_node"] or END

        self._graph_builder.add_conditional_edges(node_name, condition)

    def add_subgraph_node(
        self,
        subgraph_node_data: SubGraphNode,
        unique_subgraph_list: list[SubGraphData],
        stop_event,
        org_id: int,
        audit_retention_days: int,
        storage_credentials: StorageCredentials | None = None,
        storage_credentials_by_grant: dict[str, StorageCredentials] | None = None,
    ) -> str:
        """
        Adds a subgraph node to the graph builder.

        Args:
            storage_credentials: Temporary storage credentials forwarded into the
                subgraph so nodes nested inside it can reach storage.
        """
        builder = SubGraphNode(
            session_id=self.session_id,
            subgraph_node_data=subgraph_node_data,
            unique_subgraph_list=unique_subgraph_list,
            graph_builder=StateGraph(State),
            session_graph_builder=self,
            stop_event=stop_event,
            storage_credentials=storage_credentials,
            storage_credentials_by_grant=storage_credentials_by_grant or {},
            org_id=org_id,
            audit_retention_days=audit_retention_days,
        )

        async def inner(state: State, writer: StreamWriter):
            return await builder.run(state, writer)

        self._graph_builder.add_node(subgraph_node_data.node_name, inner)

    @property
    def end_node_result(self):
        """Getter for end_node_result"""
        return self._end_node_result

    @end_node_result.setter
    def end_node_result(self, value):
        """Setter for end_node_result, enforces dict type"""
        if not isinstance(value, dict):
            raise TypeError("end_node_result must be a dict")
        self._end_node_result = value

    def compile(self, checkpointer: BaseCheckpointSaver | None = None) -> CompiledStateGraph:
        return self._graph_builder.compile(checkpointer=checkpointer)

    def compile_from_schema(self, session_data: SessionData) -> CompiledStateGraph:
        """
        Compiles a state graph from a given session schema.

        This method constructs and compiles a state graph based on the nodes and edges
        defined in the provided session data. It iterates over every node list in the
        schema (task, agent, python, knowledge and the rest), adding each node to the
        graph. Additionally, it processes edges to establish connections between nodes
        and sets the entry point of the graph.

        Args:
            session_data (SessionData): The data containing the graph schema with nodes
                and edges definitions.

        Returns:
            CompiledStateGraph: The compiled state graph ready for execution. A flow with a
                Human approval node gets a new `InMemorySaver` checkpointer, a resumed one
                the `resumed_checkpointer` given to the builder; any other flow gets none and
                runs as before.
        """

        schema = session_data.graph

        if schema.task_node_list and self.agent_task_service is None:
            raise RuntimeError(
                f"Graph '{schema.name}' contains {len(schema.task_node_list)} task node(s) "
                "but no agent_task_service was provided to SessionGraphBuilder."
            )

        for task_node_data in schema.task_node_list:
            task_node = TaskNode(
                session_id=self.session_id,
                node_name=task_node_data.node_name,
                stop_event=self.stop_event,
                task_node_data=task_node_data,
                agent_task_service=self.agent_task_service,
                remembered_outputs_store=self.remembered_outputs_store,
                storage_credentials=storage_credentials_for(session_data, None),
            )
            self.add_node(task_node)

        if schema.key_value_node_list and self.key_value_client is None:
            raise RuntimeError(
                f"Graph '{schema.name}' contains {len(schema.key_value_node_list)} Key-Value "
                "node(s) but no key_value_client was provided to SessionGraphBuilder."
            )

        if schema.agent_node_list and self.agent_task_service is None:
            raise RuntimeError(
                f"Graph '{schema.name}' contains {len(schema.agent_node_list)} agent node(s) "
                "but no agent_task_service was provided to SessionGraphBuilder."
            )

        for agent_node_data in schema.agent_node_list:
            agent_node = AgentNode(
                session_id=self.session_id,
                node_name=agent_node_data.node_name,
                stop_event=self.stop_event,
                agent_node_data=agent_node_data,
                agent_task_service=self.agent_task_service,
                storage_credentials=storage_credentials_for(session_data, None),
            )
            self.add_node(agent_node)

        for python_node_data in schema.python_node_list:
            python_node = PythonNode(
                session_id=self.session_id,
                node_name=python_node_data.node_name,
                python_code_executor_service=self.python_code_executor_service,
                python_code_data=python_node_data.python_code,
                input_map=python_node_data.input_map,
                output_variable_path=python_node_data.output_variable_path,
                stop_event=self.stop_event,
                storage_credentials=storage_credentials_for(
                    session_data, python_node_data.python_code.storage_grant
                ),
            )
            self.add_node(python_node)

        for knowledge_node_data in schema.knowledge_node_list:
            knowledge_node = KnowledgeNode(
                session_id=self.session_id,
                node_name=knowledge_node_data.node_name,
                stop_event=self.stop_event,
                input_map=knowledge_node_data.input_map,
                output_variable_path=knowledge_node_data.output_variable_path,
                collection_id=knowledge_node_data.collection_id,
                rag_type_id=knowledge_node_data.rag_type_id,
                query=knowledge_node_data.query,
                rag_search_config=knowledge_node_data.rag_search_config,
                knowledge_search_service=self.knowledge_search_service,
                embedder_api_key=knowledge_node_data.embedder_api_key,
                llm_api_key=knowledge_node_data.llm_api_key,
                embedder_extra_headers=knowledge_node_data.embedder_extra_headers,
                llm_extra_headers=knowledge_node_data.llm_extra_headers,
                embedder_connection=knowledge_node_data.embedder_connection,
                embedder_parameters=knowledge_node_data.embedder_parameters,
                llm_connection=knowledge_node_data.llm_connection,
                llm_parameters=knowledge_node_data.llm_parameters,
                embedder_main_secret_argument=knowledge_node_data.embedder_main_secret_argument,
                llm_main_secret_argument=knowledge_node_data.llm_main_secret_argument,
                continue_on_search_error=knowledge_node_data.continue_on_search_error,
                org_id=session_data.org_id,
            )
            self.add_node(knowledge_node)

        for file_extractor_node_data in schema.file_extractor_node_list:
            file_extractor_node = FileContentExtractorNode(
                session_id=self.session_id,
                node_name=file_extractor_node_data.node_name,
                python_code_executor_service=self.python_code_executor_service,
                input_map=file_extractor_node_data.input_map,
                output_variable_path=file_extractor_node_data.output_variable_path,
                stop_event=self.stop_event,
                storage_allowed_paths=file_extractor_node_data.storage_allowed_paths,
                storage_org_prefix=file_extractor_node_data.storage_org_prefix,
                org_id=file_extractor_node_data.org_id,
                storage_credentials=storage_credentials_for(session_data, FILE_NODE_STORAGE_GRANT),
            )
            self.add_node(file_extractor_node)

        for key_value_node_data in schema.key_value_node_list:
            self.add_node(
                KeyValueNode(
                    session_id=self.session_id,
                    node_name=key_value_node_data.node_name,
                    stop_event=self.stop_event,
                    key_value_table_id=key_value_node_data.key_value_table_id,
                    mode=key_value_node_data.mode,
                    entries=key_value_node_data.entries,
                    key_value_client=self.key_value_client,
                )
            )

        for audio_transcription_node_data in schema.audio_transcription_node_list:
            audio_transcription_node = AudioTranscriptionNode(
                session_id=self.session_id,
                node_name=audio_transcription_node_data.node_name,
                python_code_executor_service=self.python_code_executor_service,
                input_map=audio_transcription_node_data.input_map,
                output_variable_path=audio_transcription_node_data.output_variable_path,
                stop_event=self.stop_event,
                storage_allowed_paths=audio_transcription_node_data.storage_allowed_paths,
                storage_org_prefix=audio_transcription_node_data.storage_org_prefix,
                org_id=audio_transcription_node_data.org_id,
                storage_credentials=storage_credentials_for(session_data, FILE_NODE_STORAGE_GRANT),
            )
            self.add_node(audio_transcription_node)

        for edge in schema.edge_list:
            self.add_edge(edge.start_key, edge.end_key)

        for decision_table_node_data in schema.decision_table_node_list:
            self.add_decision_table_node(
                decision_table_node_data=decision_table_node_data,
                storage_credentials=session_data.storage_credentials,
                org_id=session_data.org_id,
            )
        for ct_node_data in schema.classification_decision_table_node_list:
            self.add_classification_decision_table_node(
                node_data=ct_node_data,
                storage_credentials=session_data.storage_credentials,
                storage_credentials_by_grant=session_data.storage_credentials_by_grant,
                graph_id=schema.graph_id,
                org_id=session_data.org_id,
            )

        pending_resume = PendingResume(pending=session_data.resume is not None)
        for human_approval_node_data in schema.human_approval_node_list:
            self.add_human_approval_node(human_approval_node_data, pending_resume)

        for subgraph_node_data in schema.subgraph_node_list:
            self.add_subgraph_node(
                subgraph_node_data=subgraph_node_data,
                unique_subgraph_list=session_data.unique_subgraph_list,
                stop_event=self.stop_event,
                storage_credentials=session_data.storage_credentials,
                storage_credentials_by_grant=session_data.storage_credentials_by_grant,
                org_id=session_data.org_id,
                audit_retention_days=session_data.audit_retention_days,
            )

        for webhook_trigger_node_data in schema.webhook_trigger_node_data_list:
            self.add_node(
                node=WebhookTriggerNode(
                    session_id=self.session_id,
                    node_name=webhook_trigger_node_data.node_name,
                    stop_event=self.stop_event,
                    python_code_executor_service=self.python_code_executor_service,
                    python_code_data=webhook_trigger_node_data.python_code,
                    storage_credentials=storage_credentials_for(
                        session_data, webhook_trigger_node_data.python_code.storage_grant
                    ),
                )
            )
        for telegram_trigger_node_data in schema.telegram_trigger_node_data_list:
            self.add_node(
                node=TelegramTriggerNode(
                    session_id=self.session_id,
                    node_name=telegram_trigger_node_data.node_name,
                    stop_event=self.stop_event,
                    field_list=telegram_trigger_node_data.field_list,
                )
            )

        for schedule_trigger_node_data in schema.schedule_trigger_node_data_list:
            self.add_node(
                node=ScheduleTriggerNode(
                    session_id=self.session_id,
                    node_name=schedule_trigger_node_data.node_name,
                    stop_event=self.stop_event,
                )
            )

        if schema.entrypoint is not None:
            self.set_entrypoint(schema.entrypoint)
        if schema.end_node is not None:
            end_node = EndNode(
                node_name=schema.end_node.node_name,
                session_graph_builder_instance=self,
                session_id=self.session_id,
                output_map=schema.end_node.output_map,
                stop_event=self.stop_event,
            )
            self.add_node(end_node)

        return self.compile(self._checkpointer_for(session_data))

    def _checkpointer_for(self, session_data: SessionData) -> BaseCheckpointSaver | None:
        if session_data.resume is not None:
            # Without its checkpoint a resume would run the flow from an empty state.
            if self.resumed_checkpointer is None:
                raise ValueError(f"Session {self.session_id} resumes without its checkpoint")
            return self.resumed_checkpointer
        if session_data.graph.human_approval_node_list:
            return InMemorySaver()
        return None
