"""`execution_timeout` of the PythonCode behind every flow node code slot survives a graph
export and import.

Invariant: an export carries each PythonCode's execution timeout and an import restores
it. An import file can come from a deployment or release with other limits, so the import
moves a value outside this deployment's range to the nearest limit rather than failing: a
value above the maximum is saved as the maximum and one below the minimum as the minimum. A
file without the field (exported before PythonCode had a timeout) gets this deployment's
default. A value that is not a non-negative integer rejects the whole import with nothing
created.

A python tool imported as a dependency reuses an existing tool of the importing org only
when the execution timeout it would store matches too; otherwise the imported timeout
would be lost.
"""

import copy

import pytest
from rest_framework.exceptions import ValidationError

from rbac.models import Organization
from tables.import_export.enums import EntityType
from tables.import_export.registry import entity_registry
from tables.models import Graph, PythonCode
from tests.helpers import UNRESTRICTED_EXPORT_POLICY, id_mapper_without_secret_binding
from tests.python_code_slots import PYTHON_CODE_SLOT_IDS, PYTHON_CODE_SLOTS
from tools.models import PythonCodeTool

MIN_SECONDS = 3
MAX_SECONDS = 600
DEFAULT_SECONDS = 45
STORED_SECONDS = 120


@pytest.fixture(autouse=True)
def execution_timeout_limits(settings):
    settings.MAX_EXECUTION_TIMEOUT_SECONDS = MAX_SECONDS
    settings.DEFAULT_EXECUTION_TIMEOUT_SECONDS = DEFAULT_SECONDS


@pytest.fixture(params=PYTHON_CODE_SLOTS, ids=PYTHON_CODE_SLOT_IDS)
def slot(request):
    return request.param


@pytest.fixture
def export_data(default_org, slot, export_service):
    graph = Graph.objects.create(name="execution-timeout-export", org=default_org)
    slot.create(
        graph,
        PythonCode.objects.create(code="def main(): return 1", execution_timeout=STORED_SECONDS),
    )
    return export_service.export_entities(
        EntityType.GRAPH, [graph.id], policy=UNRESTRICTED_EXPORT_POLICY
    ).data


def _exported_python_code(export_data: dict, slot) -> dict:
    [node] = [
        node
        for node in export_data[EntityType.GRAPH][0]["nodes"]
        if node["node_type"] == slot.entity_type
    ]
    return node[slot.code_field]


def _with_execution_timeout(export_data: dict, slot, execution_timeout) -> dict:
    tampered = copy.deepcopy(export_data)
    _exported_python_code(tampered, slot)["execution_timeout"] = execution_timeout
    return tampered


def _imported_execution_timeout(import_service, export_data: dict, slot) -> int:
    id_mapper, _ = import_service.import_data(copy.deepcopy(export_data), EntityType.GRAPH)
    graph = Graph.objects.get(pk=id_mapper.get_created_ids(EntityType.GRAPH)[0])
    return slot.python_code_of(slot.only_node_in(graph)).execution_timeout


MISSING = object()


@pytest.mark.django_db
def test_round_trip_keeps_the_execution_timeout(import_service, export_data, slot):
    assert _exported_python_code(export_data, slot)["execution_timeout"] == STORED_SECONDS
    assert _imported_execution_timeout(import_service, export_data, slot) == STORED_SECONDS


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("file_value", "stored"),
    [
        pytest.param(MISSING, DEFAULT_SECONDS, id="missing-gets-default"),
        pytest.param(MAX_SECONDS * 100, MAX_SECONDS, id="above-maximum"),
        pytest.param(2, MIN_SECONDS, id="below-minimum"),
    ],
)
def test_import_moves_the_execution_timeout_into_range(
    import_service, export_data, slot, file_value, stored
):
    tampered = copy.deepcopy(export_data)
    python_code = _exported_python_code(tampered, slot)
    if file_value is MISSING:
        del python_code["execution_timeout"]
    else:
        python_code["execution_timeout"] = file_value

    assert _imported_execution_timeout(import_service, tampered, slot) == stored


@pytest.mark.django_db
@pytest.mark.parametrize("invalid", [-1, None], ids=["negative", "null"])
def test_invalid_value_rolls_back_the_whole_import(import_service, export_data, slot, invalid):
    tampered = _with_execution_timeout(export_data, slot, invalid)
    graph_count_before = Graph.objects.count()
    python_code_count_before = PythonCode.objects.count()

    with pytest.raises(ValidationError, match="execution_timeout"):
        import_service.import_data(tampered, EntityType.GRAPH)

    assert Graph.objects.count() == graph_count_before
    assert PythonCode.objects.count() == python_code_count_before


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("file_value", "stored"),
    [(STORED_SECONDS, STORED_SECONDS), (2, MIN_SECONDS)],
    ids=["kept", "below-minimum"],
)
def test_python_tool_imported_into_another_org_keeps_the_execution_timeout(
    default_org, export_service, import_service, file_value, stored
):
    tool = _python_tool_with_timeout(default_org, STORED_SECONDS)
    export_data = export_service.export_entities(
        EntityType.PYTHON_CODE_TOOL, [tool.id], policy=UNRESTRICTED_EXPORT_POLICY
    ).data
    export_data[EntityType.PYTHON_CODE_TOOL][0]["python_code"]["execution_timeout"] = file_value
    other_org = Organization.objects.create(name="execution-timeout-tool-importer")

    id_mapper, _ = import_service.import_data(
        export_data, EntityType.PYTHON_CODE_TOOL, org_id=other_org.id
    )

    [imported_id] = id_mapper.get_created_ids(EntityType.PYTHON_CODE_TOOL)
    imported_tool = PythonCodeTool.objects.select_related("python_code").get(pk=imported_id)
    assert imported_tool.org_id == other_org.id
    assert imported_tool.python_code.execution_timeout == stored


def _python_tool_with_timeout(org, execution_timeout: int) -> PythonCodeTool:
    return PythonCodeTool.objects.create(
        name="execution-timeout-reuse-tool",
        description="tool",
        python_code=PythonCode.objects.create(
            code="def main(): return 1", execution_timeout=execution_timeout
        ),
        org=org,
    )


def _exported_tool(export_service, tool: PythonCodeTool) -> dict:
    export_data = export_service.export_entities(
        EntityType.PYTHON_CODE_TOOL, [tool.id], policy=UNRESTRICTED_EXPORT_POLICY
    ).data
    return copy.deepcopy(export_data[EntityType.PYTHON_CODE_TOOL][0])


def _import_tool_as_dependency(tool_data: dict, org) -> PythonCodeTool:
    strategy = entity_registry.get_strategy(EntityType.PYTHON_CODE_TOOL)
    return strategy.import_entity(
        tool_data, id_mapper_without_secret_binding(), is_main=False, org_id=org.id
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("existing_timeout", "file_value", "reused", "stored"),
    [
        pytest.param(STORED_SECONDS, STORED_SECONDS, True, STORED_SECONDS, id="same-timeout"),
        pytest.param(
            STORED_SECONDS, STORED_SECONDS + 1, False, STORED_SECONDS + 1, id="other-timeout"
        ),
        pytest.param(MAX_SECONDS, MAX_SECONDS * 100, True, MAX_SECONDS, id="compared-as-stored"),
        pytest.param(DEFAULT_SECONDS, MISSING, True, DEFAULT_SECONDS, id="missing-matches-default"),
        pytest.param(STORED_SECONDS, MISSING, False, DEFAULT_SECONDS, id="missing-other-timeout"),
    ],
)
def test_python_tool_dependency_is_reused_only_when_the_stored_timeout_matches(
    default_org, export_service, existing_timeout, file_value, reused, stored
):
    tool = _python_tool_with_timeout(default_org, existing_timeout)
    tool_data = _exported_tool(export_service, tool)
    if file_value is MISSING:
        del tool_data["python_code"]["execution_timeout"]
    else:
        tool_data["python_code"]["execution_timeout"] = file_value

    imported = _import_tool_as_dependency(tool_data, default_org)

    assert (imported.pk == tool.pk) is reused
    imported.python_code.refresh_from_db()
    assert imported.python_code.execution_timeout == stored
