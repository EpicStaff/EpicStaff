"""Collector for the storage accounts a session's code needs.

Walks SessionData and its sub-flows for the code that uses storage, and groups it by the
key of the file access it runs with: each key is one account.
"""

from collections import deque
from dataclasses import dataclass, field

from pydantic import BaseModel
from src.shared.models.graph_nodes import GraphData
from src.shared.models.sessions import SessionData
from src.shared.models.storage_scope import StorageScopedData
from src.shared.models.tools import BaseToolData, PythonCodeToolData


@dataclass(frozen=True)
class StorageDemand:
    """The storage accounts the storage-using code of a session calls for.

    Attributes:
        node_names_by_key: The names of the nodes that use each `storage_access_key`, in
            the order met.
        tool_code_by_key: The keys only python tools of agent and task nodes use, with that
            code itself (the session's own objects, not copies). Whether a tool touches
            files at all is unknown before it runs, so these accounts are best-effort.
    """

    node_names_by_key: dict[str, list[str]] = field(default_factory=dict)
    tool_code_by_key: dict[str, list[StorageScopedData]] = field(default_factory=dict)


def collect_storage_demand(session_data: SessionData) -> StorageDemand:
    """Find the storage-using machines of a session and its sub-flows, by access key.

    A python node, webhook trigger, classification decision table slot, File Extractor
    and Audio node counts when it uses storage; an agent or task node through each of its
    python tools that uses storage, which runs with the node's access key.

    Only the sub-flows that run inside this session count: a Subflow node with
    `separate_session` starts its flow as a session of its own, which gets its own
    accounts, so that flow and what only it reaches are left out.

    Returns:
        The demand; empty when no code uses storage.
    """
    walker = _StorageDemandWalker()
    subgraphs = {subgraph.id: subgraph.data for subgraph in session_data.unique_subgraph_list}
    reached: set[int] = set()
    pending = deque([session_data.graph])
    while pending:
        graph = pending.popleft()
        walker.visit_graph(graph)
        for node in graph.subgraph_node_list:
            if node.separate_session or node.subgraph_id in reached:
                continue
            reached.add(node.subgraph_id)
            if node.subgraph_id in subgraphs:
                pending.append(subgraphs[node.subgraph_id])
    return StorageDemand(
        node_names_by_key=walker.node_names_by_key,
        tool_code_by_key={
            key: code
            for key, code in walker.tool_code_by_key.items()
            if key not in walker.keys_of_node_code
        },
    )


class _StorageDemandWalker:
    def __init__(self):
        self.node_names_by_key: dict[str, list[str]] = {}
        self.tool_code_by_key: dict[str, list[StorageScopedData]] = {}
        self.keys_of_node_code: set[str] = set()

    def visit_graph(self, graph: GraphData) -> None:
        for node in graph.webhook_trigger_node_data_list:
            self._record_node_code(node.python_code, node.node_name)

        for node in graph.python_node_list:
            self._record_node_code(node.python_code, node.node_name)

        for node in graph.file_extractor_node_list:
            self._record_node_code(node, node.node_name)

        for node in graph.audio_transcription_node_list:
            self._record_node_code(node, node.node_name)

        for node in graph.classification_decision_table_node_list:
            if node.pre_python_code:
                self._record_node_code(node.pre_python_code, node.node_name)
            if node.post_python_code:
                self._record_node_code(node.post_python_code, node.node_name)

        for node in [*graph.agent_node_list, *graph.task_node_list]:
            self._visit_tools(node.tools, node.node_name)

    def _visit_tools(self, tools: list[BaseToolData], node_name: str) -> None:
        for tool in tools:
            if isinstance(tool.data, PythonCodeToolData):
                code = tool.data.python_code
                if self._record(code, node_name):
                    self.tool_code_by_key.setdefault(code.storage_access_key, []).append(code)

    def _record_node_code(self, scoped: BaseModel, node_name: str) -> None:
        if self._record(scoped, node_name):
            self.keys_of_node_code.add(scoped.storage_access_key)

    def _record(self, scoped: BaseModel, node_name: str) -> bool:
        """Count `scoped` under its access key; False when it uses no storage."""
        if not isinstance(scoped, StorageScopedData) or not scoped.use_storage:
            return False
        if scoped.storage_access_key is None:
            return False
        names = self.node_names_by_key.setdefault(scoped.storage_access_key, [])
        if node_name not in names:
            names.append(node_name)
        return True
