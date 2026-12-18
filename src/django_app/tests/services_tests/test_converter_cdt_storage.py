"""Storage a classification decision table's pre and post code slots get from the converter.

Both slots always get the session's storage scope; what each may reach is the rows of
its flow's Flow files that slot picks.
"""

import pytest

from ai_models.services.org_default_model_resolver import OrgDefaultModelResolver
from rbac.models import Organization
from rbac.models.enums import Permission
from tables.models import (
    ClassificationDecisionTableNode,
    Graph,
    GraphStorageFilePermission,
    PythonCode,
    StorageFile,
)
from tables.services.converter_service import ConverterService
from utils.graph_utils import NodeNameResolver


def _code() -> PythonCode:
    return PythonCode.objects.create(code="def main(**kw): return kw")


def _convert(node, graph_id, session_id):
    return ConverterService().convert_classification_decision_table_node_to_pydantic(
        node,
        resolver=NodeNameResolver(graph_id=node.graph_id),
        graph_id=graph_id,
        session_id=session_id,
        default_model_resolver=OrgDefaultModelResolver(None, roles=()),
    )


@pytest.mark.django_db
def test_each_slot_gets_the_session_scope_and_its_own_picks():
    org = Organization.objects.create(name="Org CDT A")
    graph = Graph.objects.create(name="cdt-g1", org=org)
    row = GraphStorageFilePermission.objects.create(
        graph=graph,
        storage_file=StorageFile.objects.create(org=org, name="in.csv", path="in.csv"),
        permissions=int(Permission.READ),
    )
    node = ClassificationDecisionTableNode.objects.create(
        graph=graph, pre_python_code=_code(), post_python_code=_code()
    )
    node.pre_graph_storage_file_permissions.add(row)

    data = _convert(node, graph.pk, session_id=7)

    for slot in (data.pre_python_code, data.post_python_code):
        assert slot.use_storage is True
        assert slot.org_id == org.pk
        assert slot.storage_org_prefix == f"org_{org.pk}"
    assert data.pre_python_code.storage_allowed_paths == ["in.csv", "sessions/7/"]
    assert data.post_python_code.storage_allowed_paths == ["sessions/7/"]
    assert data.pre_python_code.storage_access_key != data.post_python_code.storage_access_key


@pytest.mark.django_db
def test_a_slot_without_code_is_not_converted():
    graph = Graph.objects.create(name="cdt-g3", org=Organization.objects.create(name="Org CDT C"))
    node = ClassificationDecisionTableNode.objects.create(graph=graph, pre_python_code=_code())

    data = _convert(node, graph.pk, session_id=7)

    assert data.pre_python_code.use_storage is True
    assert data.post_python_code is None
