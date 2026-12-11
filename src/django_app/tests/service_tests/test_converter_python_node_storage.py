"""Storage scope a python node's or webhook trigger node's code gets in a real run:
the graph's attached files, then the session's own `sessions/<id>/` folder. A run
without a session is pinned through the endpoint in
tests/api_tests/test_run_python_code_target.py."""

import pytest

from ai_models.services.org_default_model_resolver import OrgDefaultModelResolver
from rbac.models import Organization
from tables.models import Edge, Graph, PythonCode, PythonNode, Session, StartNode
from tables.models.graph_models import GraphStorageFile, StorageFile, WebhookTriggerNode
from tables.services.converter_service import ConverterService
from tables.services.session_manager_service import SessionManagerService


@pytest.fixture
def org(db):
    return Organization.objects.create(name="Org python node storage")


@pytest.fixture
def graph(org):
    graph = Graph.objects.create(name="python-node-storage", org=org)
    storage_file = StorageFile.objects.create(org=org, name="input.csv", path="docs/input.csv")
    GraphStorageFile.objects.create(graph=graph, storage_file=storage_file)
    return graph


def _python_code():
    return PythonCode.objects.create(code="def main(): return 1", entrypoint="main")


def _python_node(graph):
    return PythonNode.objects.create(graph=graph, python_code=_python_code())


def _webhook_trigger_node(graph):
    return WebhookTriggerNode.objects.create(
        graph=graph, node_name="webhook_entry", python_code=_python_code()
    )


NODE_KINDS = [
    pytest.param(_python_node, ConverterService.convert_python_node_to_pydantic, id="python_node"),
    pytest.param(
        _webhook_trigger_node,
        ConverterService.convert_webhook_trigger_node_to_pydantic,
        id="webhook_trigger_node",
    ),
]


@pytest.mark.django_db
@pytest.mark.parametrize(("make_node", "convert"), NODE_KINDS)
def test_real_run_gets_attached_files_then_the_session_folder(org, graph, make_node, convert):
    node = make_node(graph)

    data = convert(ConverterService(), node, graph_id=graph.pk, session_id=17)

    assert data.python_code.use_storage is True
    assert data.python_code.storage_allowed_paths == ["docs/input.csv", "sessions/17/"]
    assert data.python_code.storage_org_prefix == f"org_{org.pk}"
    assert data.python_code.session_id == 17
    assert data.python_code.org_id == org.pk


@pytest.mark.django_db
@pytest.mark.parametrize(("make_node", "convert"), NODE_KINDS)
def test_node_without_graph_id_gets_no_storage_scope(graph, make_node, convert):
    node = make_node(graph)

    data = convert(ConverterService(), node, session_id=17)

    assert data.python_code.storage_allowed_paths is None
    assert data.python_code.storage_org_prefix is None


@pytest.mark.django_db
def test_session_graph_data_gives_a_webhook_trigger_node_its_session_folder(org, graph):
    node = _webhook_trigger_node(graph)
    # _build_graph_data requires a resolvable entrypoint before it will return.
    start_node = StartNode.objects.create(graph=graph, variables={})
    Edge.objects.create(graph=graph, start_node_id=start_node.id, end_node_id=node.id)
    session = Session.objects.create(
        graph=graph, status=Session.SessionStatus.PENDING, variables={}
    )

    # _build_graph_data has no public wrapper; it is the unit that assembles GraphData.
    graph_data = SessionManagerService()._build_graph_data(
        graph,
        None,
        session,
        start_node=start_node,
        default_model_resolver=OrgDefaultModelResolver(graph.org_id, roles=()),
    )

    [node_data] = graph_data.webhook_trigger_node_data_list
    assert node_data.python_code.storage_allowed_paths == [
        "docs/input.csv",
        f"sessions/{session.pk}/",
    ]
    assert node_data.python_code.storage_org_prefix == f"org_{org.pk}"
    assert node_data.python_code.session_id == session.pk
    assert node_data.python_code.org_id == org.pk
