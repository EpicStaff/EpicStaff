"""
The boundary step both import services run (prepare_import_data).
"""

import json

import pytest
from django.urls import reverse
from rest_framework.exceptions import ValidationError

from tests.fixtures import *  # noqa: F401,F403
from tests.helpers import data_to_json_file
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

from agents.models import AgentDefinition, Surface

from import_export.constants import IMPORT_VERSION
from agents.import_export.constants import OWNED_SURFACE_ENTRIES_KEY
from import_export.enums import EntityType
from import_export.preparation import prepare_import_data
from tables.models import Graph, StartNode
from tables.models.label_models import Label
from tools.models import McpTool, PythonCodeTool


def _surface(**overrides):
    return {
        "id": 1,
        "name": "surf",
        "instructions": "text",
        "tools": {
            EntityType.PYTHON_CODE_TOOL: [{"python_tool_id": 7, "mode": "allow"}],
            EntityType.MCP_TOOL: [{"mcp_tool_id": 8, "mode": "deny"}],
        },
        **overrides,
    }


def _python_tool(**overrides):
    return {
        "id": 7,
        "name": "py",
        "description": "description",
        "variables": [],
        "built_in": False,
        "python_code": {
            "code": "def main(): return 1",
            "libraries": "",
            "entrypoint": "main",
            "global_kwargs": {},
        },
        "labels": [],
        **overrides,
    }


def _python_code(**overrides):
    return _python_tool(python_code={**_python_tool()["python_code"], **overrides})


def _mcp_tool(**overrides):
    return {
        "id": 8,
        "name": "mcp",
        "transport": "https://example.com/mcp",
        "tool_name": "search",
        "timeout": 30.0,
        "init_timeout": 10,
        "labels": [],
        **overrides,
    }


def _agent(**overrides):
    return {
        "id": 10,
        "name": "agent",
        "owned_surfaces": [1],
        "default_surfaces": [{"surface_id": 1, "place": "chat"}],
        **overrides,
    }


class TestSurfaceEntries:
    def test_well_formed_entry_and_missing_instructions_pass(self):
        entry_without_instructions = _surface()
        del entry_without_instructions["instructions"]

        prepare_import_data(
            {
                EntityType.SURFACE: [
                    _surface(),
                    entry_without_instructions,
                    _surface(id=3, name="numeric", instructions=5),
                ]
            }, organization_id=None
        )

    @pytest.mark.parametrize(
        "entry",
        [
            "not an object",
            _surface(id="1"),
            _surface(instructions=None),
            _surface(tools=[]),
            _surface(tools={EntityType.MCP_TOOL: [{"mcp_tool_id": 8, "mode": "sometimes"}]}),
            _surface(
                tools={
                    EntityType.PYTHON_CODE_TOOL: [
                        {"python_tool_id": 7, "mode": "allow"},
                        {"python_tool_id": 7, "mode": "deny"},
                    ]
                }
            ),
        ],
    )
    def test_malformed_entry_is_rejected(self, entry):
        with pytest.raises(ValidationError):
            prepare_import_data({EntityType.SURFACE: [entry]}, organization_id=None)


class TestAgentEntries:
    @pytest.mark.parametrize(
        "entry",
        [
            "not an object",
            _agent(id="10"),
            _agent(owned_surfaces=["1"]),
            _agent(default_surfaces=[{"surface_id": 1, "place": "everywhere"}]),
            _agent(llm_config="7"),
        ],
    )
    def test_malformed_entry_is_rejected(self, entry):
        with pytest.raises(ValidationError):
            prepare_import_data(
                {EntityType.SURFACE: [_surface()], EntityType.AGENT_DEFINITION: [entry]}, organization_id=None
            )

    def test_default_on_another_agents_surface_missing_from_the_file_is_left_to_the_importer(
        self,
    ):
        # No Surface entry to copy: the importer drops the row like any unmapped surface id.
        prepared = prepare_import_data(
            {
                EntityType.SURFACE: [],
                EntityType.AGENT_DEFINITION: [
                    _agent(default_surfaces=[]),
                    _agent(
                        id=11,
                        owned_surfaces=[],
                        default_surfaces=[{"surface_id": 1, "place": "flow"}],
                    ),
                ],
            }, organization_id=None
        )

        borrower = _agent_entry(prepared, 11)
        assert borrower["default_surfaces"] == [{"surface_id": 1, "place": "flow"}]
        assert _owned_entry_summary(borrower) == []


def _borrowing_bundle():
    """The shape release 1.3.2 left behind: agent 9, a renamed copy of agent 2,
    and the nodes running it point at surfaces 2 and 3, which agent 2 owns."""
    return {
        EntityType.SURFACE: [
            _surface(id=2, name="Philosopher"),
            _surface(id=3, name="banana"),
            _surface(id=4, name="shared"),
        ],
        EntityType.AGENT_DEFINITION: [
            _agent(
                id=2,
                name="Philosopher",
                owned_surfaces=[2, 3],
                default_surfaces=[
                    {"surface_id": 2, "place": "flow"},
                    {"surface_id": 3, "place": "realtime"},
                ],
            ),
            _agent(
                id=9,
                name="Philosopher #2",
                owned_surfaces=[],
                default_surfaces=[
                    {"surface_id": 2, "place": "flow"},
                    {"surface_id": 3, "place": "realtime"},
                    {"surface_id": 4, "place": "all"},
                ],
            ),
        ],
        EntityType.GRAPH: [
            {
                "id": 10,
                "name": "Every Node Gang #4",
                "nodes": [
                    {
                        "node_type": "AgentNode",
                        "id": 102,
                        "agent_definition": 9,
                        "surface_list": [2, 4],
                    },
                    {
                        "node_type": "TaskNode",
                        "id": 103,
                        "agent_definition": 9,
                        "surface_list": [2],
                    },
                    {
                        "node_type": "AgentNode",
                        "id": 104,
                        "agent_definition": 2,
                        "surface_list": [2],
                    },
                    {"node_type": "PythonNode", "id": 105, "surface_list": [2]},
                ],
            }
        ],
    }


def _agent_entry(prepared, agent_id):
    return next(entry for entry in prepared[EntityType.AGENT_DEFINITION] if entry["id"] == agent_id)


def _owned_entry_summary(agent_entry):
    return [(entry["id"], entry["name"]) for entry in agent_entry[OWNED_SURFACE_ENTRIES_KEY]]


def _surface_lists(prepared):
    return {node["id"]: node["surface_list"] for node in prepared[EntityType.GRAPH][0]["nodes"]}


def _copy_ids(prepared, agent_id=9):
    """The borrower's copies by the name of the surface they copy."""
    return {
        entry["name"]: entry["id"]
        for entry in _agent_entry(prepared, agent_id)[OWNED_SURFACE_ENTRIES_KEY]
    }


_BUNDLE_SURFACE_IDS = {2, 3, 4}


class TestBorrowedOwnedSurfaces:
    def test_borrow_by_a_node_only_is_repaired(self):
        bundle = _borrowing_bundle()
        _agent_entry(bundle, 9)["default_surfaces"] = []

        prepared = prepare_import_data(bundle, organization_id=None)

        copy_ids = _copy_ids(prepared)
        assert list(copy_ids) == ["Philosopher"]
        assert _surface_lists(prepared)[102] == [copy_ids["Philosopher"], 4]

    def test_copy_id_skips_every_surface_id_the_file_references(self):
        bundle = _borrowing_bundle()
        # 40 and 41 have no Surface entry; a copy under either id would be wired to
        # that node, including one whose agent was deleted.
        nodes = bundle[EntityType.GRAPH][0]["nodes"]
        nodes[2]["surface_list"] = [2, 40]
        nodes.append(
            {"node_type": "AgentNode", "id": 106, "agent_definition": None, "surface_list": [41]}
        )

        prepared = prepare_import_data(bundle, organization_id=None)

        assert not set(_copy_ids(prepared).values()) & {*_BUNDLE_SURFACE_IDS, 40, 41}

    def test_clean_bundle_gets_no_copies(self):
        bundle = _borrowing_bundle()
        borrower = _agent_entry(bundle, 9)
        borrower["default_surfaces"] = [{"surface_id": 4, "place": "all"}]
        for node in bundle[EntityType.GRAPH][0]["nodes"][:2]:
            node["agent_definition"] = 2

        prepared = prepare_import_data(bundle, organization_id=None)

        assert _owned_entry_summary(_agent_entry(prepared, 9)) == []
        assert _surface_lists(prepared) == {102: [2, 4], 103: [2], 104: [2], 105: [2]}
        assert [entry["id"] for entry in prepared[EntityType.SURFACE]] == [4]

    @pytest.mark.parametrize(
        "node",
        [
            {"node_type": "AgentNode", "id": 106, "agent_definition": None, "surface_list": [2]},
            {"node_type": "AgentNode", "id": 106, "agent_definition": "9", "surface_list": [2]},
            {"node_type": "TaskNode", "id": 106, "agent_definition": 9, "surface_list": "2"},
        ],
    )
    def test_node_without_a_borrowing_agent_is_left_alone(self, node):
        bundle = _borrowing_bundle()
        _agent_entry(bundle, 9)["default_surfaces"] = []
        bundle[EntityType.GRAPH][0]["nodes"] = [node]

        prepared = prepare_import_data(bundle, organization_id=None)

        assert prepared[EntityType.GRAPH][0]["nodes"] == [node]
        assert _owned_entry_summary(_agent_entry(prepared, 9)) == []

    def test_node_that_is_not_an_object_is_rejected(self):
        bundle = _borrowing_bundle()
        bundle[EntityType.GRAPH][0]["nodes"] = ["not an object"]

        with pytest.raises(ValidationError):
            prepare_import_data(bundle, organization_id=None)


_PREPARATION_MODULE = "agents.import_export.agent_surface_preparation"


class TestBorrowedSurfaceCopyLimits:
    @staticmethod
    def _bundle_copying_a_large_surface_three_times():
        """Agents 9, 11 and 12 borrow surface 2, whose entry is 1172 bytes of UTF-8
        JSON; agent 9 also borrows surface 3, 171 bytes. The copies total 3687 bytes."""
        bundle = _borrowing_bundle()
        # Two bytes each in UTF-8, six in an ASCII-escaped dump.
        bundle[EntityType.SURFACE][0]["instructions"] = "é" * 500
        bundle[EntityType.AGENT_DEFINITION].extend(
            _agent(
                id=agent_id,
                name=f"Philosopher #{agent_id}",
                owned_surfaces=[],
                default_surfaces=[{"surface_id": 2, "place": "flow"}],
            )
            for agent_id in (11, 12)
        )
        return bundle

    def test_copies_at_the_size_limit_pass(self, monkeypatch):
        monkeypatch.setattr(f"{_PREPARATION_MODULE}.MAX_BORROWED_SURFACE_COPY_BYTES", 3687)

        prepared = prepare_import_data(self._bundle_copying_a_large_surface_three_times(), organization_id=None)

        for agent_id in (9, 11, 12):
            assert "Philosopher" in _copy_ids(prepared, agent_id)

    def test_copies_one_byte_over_the_size_limit_are_rejected(self, monkeypatch):
        monkeypatch.setattr(f"{_PREPARATION_MODULE}.MAX_BORROWED_SURFACE_COPY_BYTES", 3686)

        with pytest.raises(ValidationError):
            prepare_import_data(self._bundle_copying_a_large_surface_three_times(), organization_id=None)

    def test_lone_surrogate_in_a_borrowed_surface_is_measured(self):
        # json.loads accepts "\ud800"; strict UTF-8 encoding would raise on it.
        bundle = _borrowing_bundle()
        bundle[EntityType.SURFACE][0]["note"] = "\ud800"

        prepared = prepare_import_data(bundle, organization_id=None)

        assert "Philosopher" in _copy_ids(prepared, 9)


class TestToolEntries:
    def test_well_formed_and_legacy_entries_pass(self):
        legacy_python_tool = _python_tool(
            created_at="2020-01-01T00:00:00Z",
            updated_at="2020-01-02T00:00:00Z",
            is_soft_deleted=False,
            soft_deleted_at=None,
        )
        del legacy_python_tool["python_code"]["entrypoint"]
        del legacy_python_tool["python_code"]["global_kwargs"]

        prepare_import_data(
            {
                EntityType.PYTHON_CODE_TOOL: [
                    _python_tool(),
                    legacy_python_tool,
                    _python_tool(id=70, name=5, description=5, use_storage="yes"),
                    _python_code(code=5),
                ],
                EntityType.MCP_TOOL: [
                    _mcp_tool(),
                    _mcp_tool(id=9, init_timeout=10.5),
                    _mcp_tool(id=10, timeout="30"),
                ],
            }, organization_id=None
        )

    @pytest.mark.parametrize(
        "entry",
        [
            "not an object",
            _python_tool(name=""),
            _python_tool(python_code=None),
            _python_code(entrypoint="obj.method"),
        ],
    )
    def test_malformed_python_tool_is_rejected(self, entry):
        with pytest.raises(ValidationError):
            prepare_import_data({EntityType.PYTHON_CODE_TOOL: [entry]}, organization_id=None)

    @pytest.mark.parametrize(
        "overrides",
        [
            {"timeout": "abc"},
            {"transport": "not a url"},
        ],
    )
    def test_malformed_mcp_tool_is_rejected(self, overrides):
        with pytest.raises(ValidationError):
            prepare_import_data({EntityType.MCP_TOOL: [_mcp_tool(**overrides)]}, organization_id=None)

    def test_a_rejected_tool_is_named_by_its_name_not_its_file_id(self):
        # The id is the one inside the export file: it means nothing to the user.
        entry = {
            **_python_code(entrypoint="run-tool"),
            "id": 50,
            "name": "bad_entrypoint_tool",
        }

        with pytest.raises(ValidationError) as exc:
            prepare_import_data({EntityType.PYTHON_CODE_TOOL: [entry]}, organization_id=None)

        [message] = exc.value.detail["detail"]
        assert "'bad_entrypoint_tool'" in message
        assert "entrypoint" in message
        assert "PythonCodeTool 50" not in message

    @pytest.mark.parametrize(
        "name_override",
        [
            pytest.param({"name": ""}, id="blank name"),
            pytest.param({"name": 5}, id="name not text"),
        ],
    )
    def test_a_rejected_tool_without_a_usable_name_is_named_by_its_file_id(
        self, name_override
    ):
        entry = {**_python_code(entrypoint="run-tool"), "id": 50, **name_override}

        with pytest.raises(ValidationError) as exc:
            prepare_import_data({EntityType.PYTHON_CODE_TOOL: [entry]}, organization_id=None)

        messages = exc.value.detail["detail"]
        assert messages
        # The id label is followed by " python_code:" or, for an entry-level field, ":".
        assert all(
            str(message).startswith(("PythonCodeTool 50 ", "PythonCodeTool 50:"))
            for message in messages
        ), messages

    def test_every_bad_entry_is_listed(self):
        with pytest.raises(ValidationError) as exc:
            prepare_import_data(
                {
                    EntityType.PYTHON_CODE_TOOL: [_python_tool(description=True)],
                    EntityType.MCP_TOOL: [_mcp_tool(timeout="abc")],
                    EntityType.SURFACE: [_surface(instructions=None)],
                }, organization_id=None
            )

        assert len(exc.value.detail["detail"]) == 3


@pytest.mark.django_db
def test_malformed_tool_file_writes_nothing(import_service, default_org):
    tools_before = (PythonCodeTool.objects.count(), McpTool.objects.count())
    data = {
        EntityType.PYTHON_CODE_TOOL: [_python_tool()],
        EntityType.MCP_TOOL: [_mcp_tool(timeout="abc")],
    }

    with pytest.raises(ValidationError):
        import_service.import_data(json.loads(json.dumps(data)), EntityType.GRAPH)

    assert (PythonCodeTool.objects.count(), McpTool.objects.count()) == tools_before


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("entity_type", "entry_name", "labels"),
    [
        (EntityType.AGENT_DEFINITION, "AgentDefinition 10", ["abc"]),
        (EntityType.SURFACE, "Surface 1", ["abc"]),
        (EntityType.PYTHON_CODE_TOOL, "PythonCodeTool 7", ["abc"]),
        (EntityType.MCP_TOOL, "MCPTool 8", ["abc"]),
        (EntityType.GRAPH, "Flow 20", ["abc"]),
        (EntityType.GRAPH, "Flow 20", [{}]),
        (EntityType.GRAPH, "Flow 20", None),
    ],
)
def test_labels_that_are_not_a_list_of_ids_are_refused_and_nothing_is_written(
    client_as, admin_acme, acme, entity_type, entry_name, labels
):
    data = {
        "version": IMPORT_VERSION,
        "main_entity": EntityType.GRAPH,
        EntityType.AGENT_DEFINITION: [_agent(labels=[])],
        EntityType.SURFACE: [_surface(labels=[])],
        EntityType.PYTHON_CODE_TOOL: [_python_tool()],
        EntityType.MCP_TOOL: [_mcp_tool()],
        EntityType.GRAPH: [
            {"id": 20, "name": "flow", "metadata": {}, "nodes": [], "labels": []}
        ],
    }
    data[entity_type][0]["labels"] = labels

    response = client_as(admin_acme).post(
        reverse("graphs-import-entity"),
        {"file": data_to_json_file(data=data, filename="export.json")},
        format="multipart",
        HTTP_X_ORGANIZATION_ID=str(acme.id),
    )

    assert response.status_code == 400, response.content
    [error] = response.json()["errors"]
    assert entry_name in error["detail"]
    assert "labels" in error["detail"]
    for model in (AgentDefinition, Surface, PythonCodeTool, McpTool, Graph):
        assert not model.objects.filter(org=acme).exists(), model


def _label_entry(**overrides):
    entry = {"id": 1, "name": "Sales", "scope": "flow", "parent": None, "metadata": {}}
    return {**entry, **overrides}


def _import_labels(client_as, user, org, labels, *, partial=False):
    """Import a file holding `labels` and a flow, or a node when `partial`."""
    data = {"version": IMPORT_VERSION, EntityType.LABEL: labels}
    if partial:
        target = Graph.objects.create(name="Target", org=org)
        StartNode.objects.create(graph=target, variables={})
        url = reverse("graphs-partial-import", args=[target.id])
        data[EntityType.PYTHON_NODE] = [
            {
                "id": 1,
                "node_type": "PythonNode",
                "node_name": "node",
                "node_number": 1,
                "input_map": {},
                "output_variable_path": None,
                "metadata": {},
                "python_code": _python_tool()["python_code"],
            }
        ]
    else:
        url = reverse("graphs-import-entity")
        data["main_entity"] = EntityType.GRAPH
        data[EntityType.GRAPH] = [
            {"id": 20, "name": "flow", "metadata": {}, "nodes": [], "labels": []}
        ]
    return client_as(user).post(
        url,
        {"file": data_to_json_file(data=data, filename="export.json")},
        format="multipart",
        HTTP_X_ORGANIZATION_ID=str(org.id),
    )


def _nested_labels(count):
    return [
        _label_entry(id=level, name=f"L{level}", parent=level - 1 or None)
        for level in range(1, count + 1)
    ]


@pytest.mark.django_db
@pytest.mark.parametrize("partial", [False, True], ids=["full", "partial"])
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("scope", ["flow"]),
        ("scope", {"a": 1}),
        ("parent", [1]),
        ("parent", {"a": 1}),
        ("name", None),
        ("name", ["Sales"]),
        ("name", " "),
        ("name", "x" * 101),
        ("name", "nul\u0000x"),
        ("id", None),
        ("id", [1]),
    ],
    ids=lambda value: value if value in ("scope", "parent", "name", "id") else repr(value)[:12],
)
def test_a_malformed_label_is_refused_and_nothing_is_written(
    client_as, admin_acme, acme, partial, field, value
):
    response = _import_labels(
        client_as, admin_acme, acme, [_label_entry(**{field: value})], partial=partial
    )

    assert response.status_code == 400, response.content
    details = [error["detail"] for error in response.json()["errors"]]
    assert any("Label" in detail and f"{field} must" in detail for detail in details), details
    assert not Label.objects.filter(org=acme).exists()
    assert not Graph.objects.filter(org=acme, name="flow").exists()


@pytest.mark.django_db
@pytest.mark.parametrize("partial", [False, True], ids=["full", "partial"])
def test_labels_nested_ten_levels_deep_are_imported(client_as, admin_acme, acme, partial):
    response = _import_labels(client_as, admin_acme, acme, _nested_labels(10), partial=partial)

    assert response.status_code == 200, response.content
    deepest = Label.objects.get(org=acme, name="L10")
    assert deepest.full_path == "L1/L2/L3/L4/L5/L6/L7/L8/L9/L10"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "labels",
    [
        _nested_labels(11),
        [_label_entry(id=number, name=f"L{number}") for number in range(1, 1002)],
    ],
    ids=["eleven-levels", "1001-labels"],
)
def test_too_deep_or_too_many_labels_are_refused_and_nothing_is_written(
    client_as, admin_acme, acme, labels
):
    response = _import_labels(client_as, admin_acme, acme, labels)

    assert response.status_code == 400, response.content
    assert not Label.objects.filter(org=acme).exists()
    assert not Graph.objects.filter(org=acme).exists()
