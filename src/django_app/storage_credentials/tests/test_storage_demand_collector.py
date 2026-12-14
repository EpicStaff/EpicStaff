"""Tests for storage demand collector.

The collector performs a recursive traversal of a session graph, identifying
all nodes with StorageScopedData.use_storage=True and aggregating their scope
information (storage_allowed_paths, storage_org_prefix).
"""

import typing

import pytest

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
from storage_credentials.services.storage_demand_collector import (
    collect_storage_demand,
    collect_storage_grant_demand,
)


def _make_python_code_data(
    use_storage: bool = False,
    storage_allowed_paths: list[str] | None = None,
    storage_org_prefix: str | None = None,
) -> PythonCodeData:
    """Helper to create PythonCodeData with storage scope."""
    return PythonCodeData(
        venv_name="test",
        code="print('test')",
        entrypoint="run",
        libraries=[],
        use_storage=use_storage,
        storage_allowed_paths=storage_allowed_paths,
        storage_org_prefix=storage_org_prefix,
    )


def _make_session_data(graph: GraphData) -> SessionData:
    """Helper to create SessionData with a graph."""
    return SessionData(
        id=1,
        org_id=1,
        audit_retention_days=0,
        graph=graph,
        unique_subgraph_list=[],
    )


def _make_empty_graph() -> GraphData:
    """Create a minimal GraphData with no storage nodes."""
    return GraphData(
        graph_id=1,
        name="test_graph",
        entrypoint="start",
        end_node=EndNodeData(node_name="end", output_map={}),
    )


@pytest.mark.parametrize("node_count", [0, 1], ids=["no-nodes", "use-storage-off"])
def test_a_graph_whose_code_does_not_use_storage_demands_none(node_count):
    graph = _make_empty_graph()
    graph.python_node_list = [
        PythonNodeData(
            node_name="py",
            python_code=_make_python_code_data(use_storage=False, storage_allowed_paths=["ignored"]),
            input_map={},
        )
    ][:node_count]

    needs_storage, union_paths, _ = collect_storage_demand(_make_session_data(graph))

    assert needs_storage is False
    assert union_paths == []


def test_every_storage_capable_node_list_is_collected():
    """Every GraphData list that can reach StorageScopedData contributes to the demand.

    Regression guard: a node list dropped from the collector's traversal silently
    stops its storage demand from being issued credentials.
    """
    graph = _make_empty_graph()
    graph.webhook_trigger_node_data_list = [
        WebhookTriggerNodeData(
            node_name="webhook",
            python_code=_make_python_code_data(
                use_storage=True, storage_allowed_paths=["p/webhook"]
            ),
        )
    ]
    graph.python_node_list = [
        PythonNodeData(
            node_name="py",
            python_code=_make_python_code_data(
                use_storage=True, storage_allowed_paths=["p/python"]
            ),
            input_map={},
        )
    ]
    graph.file_extractor_node_list = [
        FileExtractorNodeData(
            node_name="extractor", input_map={}, storage_allowed_paths=["p/extractor"]
        )
    ]
    graph.audio_transcription_node_list = [
        AudioTranscriptionNodeData(
            node_name="audio", input_map={}, storage_allowed_paths=["p/audio"]
        )
    ]
    graph.classification_decision_table_node_list = [
        ClassificationDecisionTableNodeData(
            node_name="classify",
            pre_python_code=_make_python_code_data(
                use_storage=True, storage_allowed_paths=["p/classify_pre"]
            ),
            post_python_code=_make_python_code_data(
                use_storage=True, storage_allowed_paths=["p/classify_post"]
            ),
        )
    ]
    graph.agent_node_list = [
        AgentNodeData(
            node_name="agent",
            input_map={},
            tools=[
                BaseToolData(
                    unique_name="python-code-tool:1",
                    data=PythonCodeToolData(
                        id=1,
                        name="tool",
                        description="",
                        python_code=_make_python_code_data(
                            use_storage=True, storage_allowed_paths=["p/agent_tool"]
                        ),
                    ),
                )
            ],
        )
    ]
    graph.task_node_list = [
        TaskNodeData(
            node_name="task",
            input_map={},
            tools=[
                BaseToolData(
                    unique_name="python-code-tool:2",
                    data=PythonCodeToolData(
                        id=2,
                        name="tool",
                        description="",
                        python_code=_make_python_code_data(
                            use_storage=True, storage_allowed_paths=["p/task_tool"]
                        ),
                    ),
                )
            ],
        )
    ]
    subgraph = GraphData(
        graph_id=2,
        name="subgraph",
        entrypoint="start",
        end_node=EndNodeData(node_name="end", output_map={}),
        python_node_list=[
            PythonNodeData(
                node_name="sub_py",
                python_code=_make_python_code_data(use_storage=True, storage_allowed_paths=["p/subgraph"]),
                input_map={},
            )
        ],
    )
    session = _make_session_data(graph)
    session.unique_subgraph_list = [SubGraphData(id=2, data=subgraph)]

    needs_storage, union_paths, _ = collect_storage_demand(session)

    assert needs_storage is True
    assert set(union_paths) == {
        "p/subgraph",
        "p/webhook",
        "p/python",
        "p/extractor",
        "p/audio",
        "p/classify_pre",
        "p/classify_post",
        "p/agent_tool",
        "p/task_tool",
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
        "human_approval_node_list",
    }

    actual_list_fields = {
        name
        for name, field in GraphData.model_fields.items()
        if typing.get_origin(field.annotation) is list
    }

    assert actual_list_fields == storage_capable | no_storage_fields


def test_file_nodes_demand_the_fixed_read_only_grant_and_never_the_default_account():
    """File Extractor and Audio to Text carry no grant: their code reads the attached files, no more."""
    from src.shared.models.storage_scope import StorageGrant

    graph = _make_empty_graph()
    scope = {"storage_allowed_paths": ["reports/"], "storage_org_prefix": "org_1", "org_id": 1}
    graph.file_extractor_node_list = [
        FileExtractorNodeData(node_name="extract", input_map={}, **scope)
    ]
    graph.audio_transcription_node_list = [
        AudioTranscriptionNodeData(node_name="transcribe", input_map={}, **scope)
    ]

    demand = collect_storage_grant_demand(_make_session_data(graph))

    assert demand.accounts == {"r--@1": (StorageGrant(read=True), frozenset({"reports/"}))}
    assert demand.has_ungranted is False


def _granted_python_node(name: str, grant, paths: list[str]) -> PythonNodeData:
    code = _make_python_code_data(
        use_storage=True, storage_allowed_paths=paths, storage_org_prefix="org_1"
    )
    return PythonNodeData(
        node_name=name,
        python_code=code.model_copy(update={"storage_grant": grant}),
        input_map={},
    )


def test_each_grant_is_recorded_under_its_own_flow_with_that_flows_paths():
    from src.shared.models.storage_scope import StorageGrant

    delete_grant = StorageGrant(read=True, write=True, delete=True)
    parent = _make_empty_graph()
    parent.python_node_list = [_granted_python_node("parent_node", StorageGrant(read=True), ["a.txt"])]
    child = GraphData(
        graph_id=2,
        name="child",
        entrypoint="start",
        end_node=EndNodeData(node_name="end", output_map={}),
        python_node_list=[
            _granted_python_node("child_node", delete_grant, ["b.txt"]),
            _granted_python_node("sibling_node", delete_grant, ["b.txt"]),
        ],
    )
    session = _make_session_data(parent)
    session.unique_subgraph_list = [SubGraphData(id=2, data=child)]

    demand = collect_storage_grant_demand(session)

    assert demand.accounts == {
        "r--@1": (StorageGrant(read=True), frozenset({"a.txt"})),
        "rwd@2": (delete_grant, frozenset({"b.txt"})),
    }
    assert demand.has_ungranted is False


def test_the_same_grant_in_two_flows_stays_two_accounts():
    from src.shared.models.storage_scope import StorageGrant

    grant = StorageGrant(read=True)
    parent = _make_empty_graph()
    parent.python_node_list = [_granted_python_node("parent_node", grant, ["a.txt"])]
    child = GraphData(
        graph_id=2,
        name="child",
        entrypoint="start",
        end_node=EndNodeData(node_name="end", output_map={}),
        python_node_list=[_granted_python_node("child_node", grant, ["b.txt"])],
    )
    session = _make_session_data(parent)
    session.unique_subgraph_list = [SubGraphData(id=2, data=child)]

    demand = collect_storage_grant_demand(session)

    assert {key: paths for key, (_, paths) in demand.accounts.items()} == {
        "r--@1": frozenset({"a.txt"}),
        "r--@2": frozenset({"b.txt"}),
    }


def test_only_tool_code_is_ungranted_and_it_keeps_its_own_paths():
    from src.shared.models.storage_scope import StorageGrant

    graph = _make_empty_graph()
    graph.python_node_list = [_granted_python_node("node", StorageGrant(), ["a.txt"])]
    graph.agent_node_list = [
        AgentNodeData(
            node_name="agent",
            input_map={},
            tools=[
                BaseToolData(
                    unique_name="python-code-tool:1",
                    data=PythonCodeToolData(
                        id=1,
                        name="tool",
                        description="",
                        python_code=_make_python_code_data(
                            use_storage=True,
                            storage_allowed_paths=["tool/"],
                            storage_org_prefix="org_1",
                        ),
                    ),
                )
            ],
        )
    ]

    demand = collect_storage_grant_demand(_make_session_data(graph))

    assert demand.has_ungranted is True
    assert demand.ungranted_paths == frozenset({"tool/"})
    assert demand.accounts == {"---@1": (StorageGrant(), frozenset({"a.txt"}))}
