"""Collector for the storage accounts a session's code needs.

Walks SessionData and its sub-flows for the code that uses storage, and groups it by the
key of the file access it runs with: each key is one account.
"""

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

    Returns:
        The names of the nodes that use each `storage_access_key`, in the order met;
        empty when no code uses storage.
    """
    walker = _StorageDemandWalker()
    walker.visit_graph(session_data.graph)
    for subgraph in session_data.unique_subgraph_list:
        walker.visit_graph(subgraph.data)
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
