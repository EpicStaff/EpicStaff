from io import BytesIO

import pytest

from django.urls import reverse

from ai_models.models import LLMConfig
from tables.models import Graph, PythonCode, PythonCodeTool, PythonNode
from tables.import_export.services.export_service import ExportService
from tables.import_export.registry import entity_registry
from tables.import_export.enums import EntityType

from tests.error_envelope import error_text
from tests.helpers import UNRESTRICTED_EXPORT_POLICY, data_to_json_file


def _not_a_flow_file():
    return data_to_json_file(
        data={"main_entity": EntityType.LABEL, EntityType.LABEL: []}, filename="wrong.json"
    )


def _invalid_json_file():
    file = BytesIO(b"not valid json at all {{{")
    file.name = "bad.json"
    return file


@pytest.mark.django_db
@pytest.mark.parametrize(
    "make_file",
    [
        pytest.param(_not_a_flow_file, id="main entity is not a flow"),
        pytest.param(_invalid_json_file, id="invalid json"),
    ],
)
def test_flow_import_refuses_a_file_that_is_not_a_flow_export(auth_client, make_file):
    graph_count_before = Graph.objects.count()

    response = auth_client.post(
        reverse("graphs-import-entity"), {"file": make_file()}, format="multipart"
    )

    assert response.status_code == 400
    assert Graph.objects.count() == graph_count_before


def _python_nodes(export_data):
    [flow] = export_data[EntityType.GRAPH]
    return [node for node in flow["nodes"] if node["node_type"] == EntityType.PYTHON_NODE]


def _set_python_code(export_data, value):
    [python_node] = _python_nodes(export_data)
    python_node["python_code"] = value


# Each case crashed a version conversion before the file's shape was checked.
MALFORMED_FLOW_FILES = {
    "flow nodes not a list": lambda data: data[EntityType.GRAPH][0].update(nodes="none"),
    "python_code not an object": lambda data: _set_python_code(data, "def main(): pass"),
    "tool entry not an object": lambda data: data.update({EntityType.PYTHON_CODE_TOOL: [1]}),
    "parameters not an object": lambda data: data.update(
        {EntityType.LLM_CONFIG: [{"id": 1, "parameters": [0.2]}]}
    ),
}


@pytest.mark.django_db
@pytest.mark.parametrize("malform", MALFORMED_FLOW_FILES.values(), ids=MALFORMED_FLOW_FILES.keys())
def test_a_malformed_unversioned_flow_file_is_refused_and_writes_nothing(
    auth_client, rich_seeded_db, malform
):
    graph = rich_seeded_db["graph"]
    PythonNode.objects.create(
        graph=graph,
        node_name="fetch",
        python_code=PythonCode.objects.create(code="def main(): ...", entrypoint="main"),
    )
    export_data = ExportService(entity_registry).export_entities(
        EntityType.GRAPH, [graph.id], policy=UNRESTRICTED_EXPORT_POLICY
    ).data
    # A file without a version runs through every conversion.
    del export_data["version"]
    malform(export_data)
    counts_before = (Graph.objects.count(), LLMConfig.objects.count(), PythonCodeTool.objects.count())

    response = auth_client.post(
        reverse("graphs-import-entity"),
        {"file": data_to_json_file(data=export_data, filename="flow.json")},
        format="multipart",
    )

    assert response.status_code == 400, response.content
    counts_after = (Graph.objects.count(), LLMConfig.objects.count(), PythonCodeTool.objects.count())
    assert counts_after == counts_before
