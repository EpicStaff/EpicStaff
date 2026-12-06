"""Storage scope a webhook trigger node's code gets from the converter, the same
scope a python node gets: the paths its file access list allows, then the folders the
run may write to — `sessions/<id>/` in a real run, the caller's extra folder in a run
without a session."""

import pytest

from rbac.models import Organization
from tables.models import (
    Edge,
    Graph,
    NodeStorageAccessItem,
    NodeStorageAccessList,
    PythonCode,
    Session,
    StartNode,
)
from tables.models.graph_models import StorageFile, WebhookTriggerNode
from tables.services.converter_service import ConverterService
from tables.services.session_manager_service import SessionManagerService


@pytest.fixture
def org(db):
    return Organization.objects.create(name="Org webhook trigger node storage")


@pytest.fixture
def graph(org):
    return Graph.objects.create(name="webhook-trigger-node-storage", org=org)


@pytest.fixture
def node(org, graph):
    access_list = NodeStorageAccessList.objects.create()
    NodeStorageAccessItem.objects.create(
        access_list=access_list,
        storage_file=StorageFile.objects.create(org=org, name="input.csv", path="docs/input.csv"),
        can_view="allow",
    )
    python_code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
    return WebhookTriggerNode.objects.create(
        graph=graph, node_name="webhook_entry", python_code=python_code, storage_access_list=access_list
    )


@pytest.mark.django_db
def test_run_without_session_appends_the_extra_folder(org, graph, node):
    data = ConverterService().convert_webhook_trigger_node_to_pydantic(
        node, graph_id=graph.pk, extra_storage_paths=["test-runs/webhook_trigger_node-5/"]
    )

    assert data.python_code.storage_allowed_paths == [
        "docs/input.csv",
        "test-runs/webhook_trigger_node-5/",
    ]
    assert data.python_code.storage_org_prefix == f"org_{org.pk}"
    assert data.python_code.session_id is None


@pytest.mark.django_db
def test_session_graph_data_gives_the_node_its_list_and_its_session_folder(org, graph, node):
    # _build_graph_data requires a resolvable entrypoint before it will return.
    start_node = StartNode.objects.create(graph=graph, variables={})
    Edge.objects.create(graph=graph, start_node_id=start_node.id, end_node_id=node.id)
    session = Session.objects.create(
        graph=graph, status=Session.SessionStatus.PENDING, variables={}
    )
    storage_access_by_key = {}

    # _build_graph_data has no public wrapper; it is the unit that assembles GraphData.
    graph_data = SessionManagerService()._build_graph_data(
        graph, None, session, start_node=start_node, storage_access_by_key=storage_access_by_key
    )

    [node_data] = graph_data.webhook_trigger_node_data_list
    assert node_data.python_code.storage_allowed_paths == [
        "docs/input.csv",
        f"sessions/{session.pk}/",
    ]
    assert node_data.python_code.storage_org_prefix == f"org_{org.pk}"
    assert node_data.python_code.session_id == session.pk
    assert node_data.python_code.org_id == org.pk
    assert [entry.path for entry in storage_access_by_key[node_data.python_code.storage_access_key]] == [
        "docs/input.csv"
    ]
