"""Storage scope a python node's code gets from the converter: the paths its file
access list allows, then the folders the run may write to — `sessions/<id>/` in a
real run, the caller's extra folder in a run without a session."""

import pytest

from rbac.models import Organization
from src.shared.models.storage_scope import StorageAccessEntry, StorageAction
from tables.models import Graph, NodeStorageAccessItem, NodeStorageAccessList, PythonCode, PythonNode
from tables.models.graph_models import StorageFile
from tables.services.converter_service import ConverterService


@pytest.fixture
def converter() -> ConverterService:
    return ConverterService()


@pytest.fixture
def org(db):
    return Organization.objects.create(name="Org python node storage")


@pytest.fixture
def graph(org):
    return Graph.objects.create(name="python-node-storage", org=org)


def _python_node(graph, access_list=None):
    python_code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
    return PythonNode.objects.create(
        graph=graph, python_code=python_code, storage_access_list=access_list
    )


@pytest.mark.django_db
def test_real_run_gets_what_its_list_allows_then_the_session_folder(converter, org, graph):
    access_list = NodeStorageAccessList.objects.create()
    for path, item_type, flags in (
        ("docs/input.csv", "file", {"can_view": "allow"}),
        ("reports/", "folder", {"can_edit": "deny"}),
    ):
        storage_file = StorageFile.objects.create(
            org=org, name=path, path=path, item_type=item_type
        )
        NodeStorageAccessItem.objects.create(
            access_list=access_list, storage_file=storage_file, **flags
        )
    storage_access_by_key = {}

    data = converter.convert_python_node_to_pydantic(
        _python_node(graph, access_list),
        graph_id=graph.pk,
        session_id=17,
        storage_access_by_key=storage_access_by_key,
    )

    assert data.python_code.use_storage is True
    assert data.python_code.storage_allowed_paths == ["docs/input.csv", "sessions/17/"]
    assert data.python_code.storage_org_prefix == f"org_{org.pk}"
    assert data.python_code.session_id == 17
    assert data.python_code.org_id == org.pk
    assert storage_access_by_key == {
        data.python_code.storage_access_key: [
            StorageAccessEntry(
                path="docs/input.csv",
                allowed_actions={StorageAction.READ},
                denied_actions=set(),
            ),
            StorageAccessEntry(
                path="reports/", allowed_actions=set(), denied_actions={StorageAction.WRITE}
            ),
        ]
    }


@pytest.mark.django_db
def test_run_without_session_appends_the_extra_folder(converter, org, graph):
    data = converter.convert_python_node_to_pydantic(
        _python_node(graph), graph_id=graph.pk, extra_storage_paths=["test-runs/python_node-5/"]
    )

    assert data.python_code.storage_allowed_paths == ["test-runs/python_node-5/"]
    assert data.python_code.storage_org_prefix == f"org_{org.pk}"
    assert data.python_code.session_id is None
