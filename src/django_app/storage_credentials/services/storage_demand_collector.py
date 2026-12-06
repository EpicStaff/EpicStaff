"""Collector for the storage accounts a session's code needs.

Walks SessionData and its sub-flows for the code that uses storage, and groups it by the
key of the file access it runs with: each key is one account.
"""

from collections import deque

from pydantic import BaseModel
from src.shared.models.graph_nodes import GraphData
from src.shared.models.sessions import SessionData
from src.shared.models.storage_scope import StorageScopedData
from src.shared.models.tools import BaseToolData, PythonCodeToolData


def collect_storage_demand(session_data: SessionData) -> dict[str, list[str]]:
    """Find the storage-using machines of a session and its sub-flows, by access key.

    A python node, webhook trigger, classification decision table slot, File Extractor
    and Audio node counts when it uses storage; an agent or task node through each of its
    python tools that uses storage, which runs with the node's access key.

    Only the sub-flows that run inside this session count: a Subflow node with
    `separate_session` starts its flow as a session of its own, which gets its own
    accounts, so that flow and what only it reaches are left out.

    Returns:
        The names of the nodes that use each `storage_access_key`, in the order met;
        empty when no code uses storage.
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
    return walker.node_names_by_key


class _StorageDemandWalker:
    def __init__(self):
        self.node_names_by_key: dict[str, list[str]] = {}

    def visit_graph(self, graph: GraphData) -> None:
        for node in graph.webhook_trigger_node_data_list:
            self._record(node.python_code, node.node_name)

        for node in graph.python_node_list:
            self._record(node.python_code, node.node_name)

        for node in graph.file_extractor_node_list:
            self._record(node, node.node_name)

        for node in graph.audio_transcription_node_list:
            self._record(node, node.node_name)

        for node in graph.classification_decision_table_node_list:
            if node.pre_python_code:
                self._record(node.pre_python_code, node.node_name)
            if node.post_python_code:
                self._record(node.post_python_code, node.node_name)

        for node in [*graph.agent_node_list, *graph.task_node_list]:
            self._visit_tools(node.tools, node.node_name)

    def _visit_tools(self, tools: list[BaseToolData], node_name: str) -> None:
        for tool in tools:
            if isinstance(tool.data, PythonCodeToolData):
                self._record(tool.data.python_code, node_name)

    def _record(self, scoped: BaseModel, node_name: str) -> None:
        if not isinstance(scoped, StorageScopedData) or not scoped.use_storage:
            return
        if scoped.storage_access_key is None:
            return
        names = self.node_names_by_key.setdefault(scoped.storage_access_key, [])
        if node_name not in names:
            names.append(node_name)
