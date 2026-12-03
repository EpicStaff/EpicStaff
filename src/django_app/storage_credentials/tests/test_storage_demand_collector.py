"""The storage demand collector: which code of a session needs which account.

The collector walks a session graph and its sub-flows and groups the storage-using
code by the file access key it runs with.
"""

import typing

from src.shared.models.graph_nodes import (
    AgentNodeData,
    AudioTranscriptionNodeData,
    ClassificationDecisionTableNodeData,
    EndNodeData,
    FileExtractorNodeData,
    GraphData,
    PythonNodeData,
    SubGraphData,
    TaskNodeData,
    WebhookTriggerNodeData,
)
from src.shared.models.sessions import SessionData
from src.shared.models.tools import BaseToolData, PythonCodeData, PythonCodeToolData
from storage_credentials.services.storage_demand_collector import collect_storage_demand


def _code(key: str | None, *, use_storage: bool = True) -> PythonCodeData:
    return PythonCodeData(
        code="print('test')", entrypoint="run", use_storage=use_storage, storage_access_key=key
    )


def _tools(key: str | None, *, use_storage: bool = True) -> list[BaseToolData]:
    return [
        BaseToolData(
            unique_name="python-code-tool:1",
            data=PythonCodeToolData(
                id=1, name="tool", description="", python_code=_code(key, use_storage=use_storage)
            ),
        )
    ]


def _graph(graph_id: int = 1, **node_lists) -> GraphData:
    return GraphData(
        graph_id=graph_id,
        name=f"graph {graph_id}",
        entrypoint="start",
        end_node=EndNodeData(node_name="end", output_map={}),
        **node_lists,
    )


def _session(graph: GraphData, *subgraphs: GraphData) -> SessionData:
    return SessionData(
        id=1,
        org_id=1,
        audit_retention_days=0,
        graph=graph,
        unique_subgraph_list=[SubGraphData(id=sub.graph_id, data=sub) for sub in subgraphs],
    )


def test_every_storage_capable_node_list_is_collected():
    """Regression guard: a node list dropped from the walk silently loses its credentials."""
    graph = _graph(
        webhook_trigger_node_data_list=[
            WebhookTriggerNodeData(node_name="webhook", python_code=_code("k-webhook"))
        ],
        python_node_list=[PythonNodeData(node_name="py", python_code=_code("k-python"), input_map={})],
        file_extractor_node_list=[
            FileExtractorNodeData(node_name="extractor", input_map={}, storage_access_key="k-extractor")
        ],
        audio_transcription_node_list=[
            AudioTranscriptionNodeData(node_name="audio", input_map={}, storage_access_key="k-audio")
        ],
        classification_decision_table_node_list=[
            ClassificationDecisionTableNodeData(
                node_name="classify",
                pre_python_code=_code("k-pre"),
                post_python_code=_code("k-post"),
            )
        ],
        agent_node_list=[AgentNodeData(node_name="agent", tools=_tools("k-agent"))],
        task_node_list=[TaskNodeData(node_name="task", tools=_tools("k-task"))],
    )

    assert collect_storage_demand(_session(graph)) == {
        "k-webhook": ["webhook"],
        "k-python": ["py"],
        "k-extractor": ["extractor"],
        "k-audio": ["audio"],
        "k-pre": ["classify"],
        "k-post": ["classify"],
        "k-agent": ["agent"],
        "k-task": ["task"],
    }


def test_graph_data_has_no_untriaged_node_lists():
    """Every GraphData list field is triaged as storage-capable or not.

    Tripwire: adding a list to GraphData fails here until its storage reachability
    is decided, so a new node type carrying PythonCodeData cannot be added without
    also being added to the collector.
    """
    storage_capable = {
        "webhook_trigger_node_data_list",
        "python_node_list",
        "file_extractor_node_list",
        "audio_transcription_node_list",
        "classification_decision_table_node_list",
        "agent_node_list",
        "task_node_list",
    }
    no_storage_fields = {
        "knowledge_node_list",
        "key_value_node_list",
        "subgraph_node_list",
        "edge_list",
        "decision_table_node_list",
        "telegram_trigger_node_data_list",
        "schedule_trigger_node_data_list",
    }

    actual_list_fields = {
        name
        for name, field in GraphData.model_fields.items()
        if typing.get_origin(field.annotation) is list
    }

    assert actual_list_fields == storage_capable | no_storage_fields


def test_code_without_storage_and_a_tool_without_use_storage_need_no_account():
    graph = _graph(
        python_node_list=[
            PythonNodeData(node_name="py", python_code=_code("k1", use_storage=False), input_map={})
        ],
        agent_node_list=[AgentNodeData(node_name="agent", tools=_tools("k1", use_storage=False))],
    )

    assert collect_storage_demand(_session(graph)) == {}


def test_nodes_with_one_key_share_it_across_sub_flows_and_are_each_named_once():
    parent = _graph(
        python_node_list=[
            PythonNodeData(node_name="first", python_code=_code("shared"), input_map={}),
            PythonNodeData(node_name="second", python_code=_code("own"), input_map={}),
        ],
        classification_decision_table_node_list=[
            ClassificationDecisionTableNodeData(
                node_name="classify", pre_python_code=_code("shared"), post_python_code=_code("shared")
            )
        ],
    )
    child = _graph(
        graph_id=2,
        python_node_list=[PythonNodeData(node_name="inner", python_code=_code("shared"), input_map={})],
    )

    assert collect_storage_demand(_session(parent, child)) == {
        "shared": ["first", "classify", "inner"],
        "own": ["second"],
    }
