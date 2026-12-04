"""
Integration tests for AgentNode Step 1 storage.

Covers:
- AgentNodeSerializer create with nested tasks resolving intra-node context
  refs from temp_id
- Duplicate task names within one node payload rejected
- Forward/self context references rejected
- Update: upsert-by-id semantics (update existing, add new, delete omitted)
- AgentInlineSurfaceService.apply: create / replace / delete
- bulk-save integration: POST /graphs/{id}/save/ with agent_node_list
"""

from __future__ import annotations

import uuid

import pytest
from rest_framework.test import APIRequestFactory

from ai_models.services.org_default_model_resolver import OrgDefaultModelResolver
from agents.models import AgentDefinition, Surface
from agents.models.surface_models import AgentInlineSurface, SurfaceStorageItem
from tables.models.graph_models import (
    AgentNode,
    AgentNodeTask,
    Graph,
    GraphStorageFile,
    StorageFile,
)
from tables.models.mcp_models import McpTool
from tables.models.python_models import PythonCode, PythonCodeTool
from tables.serializers.model_serializers.node_serializers.basic_node_serializers import (
    AgentNodeSerializer,
)
from agents.services.agent_inline_surface_service import AgentInlineSurfaceService
from tables.services.agent_node_payload_service import AgentNodePayloadService
from tables.services.converter_service import ConverterService
from agents.services.node_surface_service import NodeSurfaceService


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def client(auth_client):
    """`auth_client` (conftest) is authenticated as a member of `default_org`
    and sends its id as the active-org header, so `org` below is aliased to
    `default_org` rather than a separate Organization."""
    return auth_client


@pytest.fixture
def org(default_org):
    return default_org


@pytest.fixture
def org_request(org, superadmin_user):
    """Authenticated request scoped to `org`, for serializers built directly
    (not through a view). `AgentNodeSerializer`'s `graph`/`agent_definition`/
    `surface_list` fields resolve org scope from `request` via
    `OrgContextService` (see `rbac/scoping/fields.py`) —
    without a request they deny every pk. `superadmin_user` bypasses the
    membership check so this fixture doesn't need an `OrganizationUser` row
    wired up. Built directly rather than via `force_authenticate` since that
    only takes effect once DRF's `Request` wrapper runs its own
    authentication, which never happens for a serializer built by hand."""
    request = APIRequestFactory().post("/", HTTP_X_ORGANIZATION_ID=str(org.pk))
    request.user = superadmin_user
    return request


@pytest.fixture
def graph(db, org):
    return Graph.objects.create(name="agent-node-graph", org=org)


@pytest.fixture
def agent(db, org):
    return AgentDefinition.objects.create(
        org=org,
        name="agent-node-agent",
        instruction_list=[{"name": "Instruction_1.md", "content": "do things"}],
    )


@pytest.fixture
def agent_node(db, graph):
    return AgentNode.objects.create(graph=graph, node_name="agent-node-1")


@pytest.fixture
def py_tool(db, org):
    code = PythonCode.objects.create(code="def main(): pass")
    return PythonCodeTool.objects.create(
        org=org,
        name="agent-node-py-tool",
        description="test",
        python_code=code,
    )


@pytest.fixture
def mcp_tool(db, org):
    return McpTool.objects.create(
        org=org,
        name="agent-node-mcp-tool",
        transport="http://localhost/sse",
        tool_name="agent_node_tool",
    )


@pytest.fixture
def surface_a(db, org):
    return Surface.objects.create(
        org=org,
        name="agent-node-surface-a",
        instructions="be concise",
    )


@pytest.fixture
def storage_file(db, org):
    return StorageFile.objects.create(
        org=org, name="agent-node-file", path="agent-node-payload/a.txt"
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_serializer(data, instance=None, context=None):
    return AgentNodeSerializer(
        instance=instance,
        data=data,
        context=context or {},
        partial=instance is not None,
    )


# ---------------------------------------------------------------------------
# 1. Create with nested tasks — intra-node context resolved from temp_id
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_create_with_nested_tasks_resolves_context_from_temp_id(
    graph, org, org_request
):
    temp_id_a = uuid.uuid4()
    temp_id_b = uuid.uuid4()

    data = {
        "graph": graph.pk,
        "node_name": "agent-node-context",
        "tasks": [
            {"temp_id": str(temp_id_a), "name": "task-a", "order": 0},
            {
                "temp_id": str(temp_id_b),
                "name": "task-b",
                "order": 1,
                "context_task_temp_ids": [str(temp_id_a)],
            },
        ],
    }

    serializer = _make_serializer(
        data, context={"organization": org, "request": org_request}
    )
    assert serializer.is_valid(), serializer.errors
    node = serializer.save()

    task_a = AgentNodeTask.objects.get(agent_node=node, name="task-a")
    task_b = AgentNodeTask.objects.get(agent_node=node, name="task-b")

    assert list(task_b.context_tasks.values_list("id", flat=True)) == [task_a.id]


# ---------------------------------------------------------------------------
# 2. Duplicate task names rejected
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_create_rejects_duplicate_task_names(graph, org, org_request):
    data = {
        "graph": graph.pk,
        "node_name": "agent-node-dup-names",
        "tasks": [
            {"name": "same-name", "order": 0},
            {"name": "same-name", "order": 1},
        ],
    }

    serializer = _make_serializer(
        data, context={"organization": org, "request": org_request}
    )
    assert not serializer.is_valid()
    assert "tasks" in serializer.errors


# ---------------------------------------------------------------------------
# 3. Forward / self context references rejected
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_create_rejects_context_ref_to_later_or_equal_order_task(
    graph, org, org_request
):
    temp_id_a = uuid.uuid4()
    temp_id_b = uuid.uuid4()

    data = {
        "graph": graph.pk,
        "node_name": "agent-node-forward-ref",
        "tasks": [
            {
                "temp_id": str(temp_id_a),
                "name": "task-a",
                "order": 0,
                "context_task_temp_ids": [str(temp_id_b)],
            },
            {"temp_id": str(temp_id_b), "name": "task-b", "order": 0},
        ],
    }

    serializer = _make_serializer(
        data, context={"organization": org, "request": org_request}
    )
    assert not serializer.is_valid()
    assert "tasks" in serializer.errors


# ---------------------------------------------------------------------------
# 4. Update: upsert-by-id semantics
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_update_upserts_tasks_by_id_and_deletes_omitted(agent_node):
    task_to_keep = AgentNodeTask.objects.create(
        agent_node=agent_node, name="keep-me", order=0
    )
    task_to_update = AgentNodeTask.objects.create(
        agent_node=agent_node, name="update-me", order=1
    )
    task_to_delete = AgentNodeTask.objects.create(
        agent_node=agent_node, name="delete-me", order=2
    )

    new_temp_id = uuid.uuid4()
    data = {
        "tasks": [
            {"id": task_to_keep.id, "name": "keep-me", "order": 0},
            {
                "id": task_to_update.id,
                "name": "update-me-renamed",
                "order": 1,
                "context_task_ids": [task_to_keep.id],
            },
            {"temp_id": str(new_temp_id), "name": "new-task", "order": 2},
        ]
    }

    serializer = _make_serializer(data, instance=agent_node)
    assert serializer.is_valid(), serializer.errors
    node = serializer.save()

    remaining_names = set(node.tasks.values_list("name", flat=True))
    assert remaining_names == {"keep-me", "update-me-renamed", "new-task"}
    assert not AgentNodeTask.objects.filter(id=task_to_delete.id).exists()

    task_to_update.refresh_from_db()
    assert task_to_update.name == "update-me-renamed"
    assert list(task_to_update.context_tasks.values_list("id", flat=True)) == [
        task_to_keep.id
    ]


@pytest.mark.django_db
def test_update_reorders_surviving_tasks(agent_node):
    task_a = AgentNodeTask.objects.create(agent_node=agent_node, name="task-a", order=0)
    task_b = AgentNodeTask.objects.create(agent_node=agent_node, name="task-b", order=1)

    data = {
        "tasks": [
            {"id": task_a.id, "name": "task-a", "order": 1},
            {"id": task_b.id, "name": "task-b", "order": 0},
        ]
    }

    serializer = _make_serializer(data, instance=agent_node)
    assert serializer.is_valid(), serializer.errors
    serializer.save()

    task_a.refresh_from_db()
    task_b.refresh_from_db()
    assert task_a.order == 1
    assert task_b.order == 0


# ---------------------------------------------------------------------------
# 5. AgentInlineSurfaceService.apply — create / replace / delete
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_inline_surface_service_apply_create(agent_node, py_tool):
    inline = AgentInlineSurfaceService.apply(
        agent_node=agent_node,
        data={
            "instructions": "be concise",
            "python_tools": [{"python_tool": py_tool, "mode": "allow"}],
        },
    )

    assert inline.instructions == "be concise"
    assert inline.python_tools.count() == 1


@pytest.mark.django_db
def test_inline_surface_service_apply_replace_with_fewer_items(
    agent_node, py_tool, mcp_tool
):
    AgentInlineSurfaceService.apply(
        agent_node=agent_node,
        data={
            "python_tools": [{"python_tool": py_tool, "mode": "allow"}],
            "mcp_tools": [{"mcp_tool": mcp_tool, "mode": "allow"}],
        },
    )

    inline = AgentInlineSurfaceService.apply(
        agent_node=agent_node,
        data={"mcp_tools": [{"mcp_tool": mcp_tool, "mode": "deny"}]},
    )

    assert inline.python_tools.count() == 0
    assert inline.mcp_tools.count() == 1
    assert inline.mcp_tools.first().mode == "deny"


@pytest.mark.django_db
def test_inline_surface_service_apply_delete_cascades_children(agent_node, py_tool):
    inline = AgentInlineSurfaceService.apply(
        agent_node=agent_node,
        data={"python_tools": [{"python_tool": py_tool, "mode": "allow"}]},
    )
    inline_id = inline.id

    result = AgentInlineSurfaceService.apply(agent_node=agent_node, data=None)

    assert result is None
    assert not AgentInlineSurface.objects.filter(id=inline_id).exists()


# ---------------------------------------------------------------------------
# 6. bulk-save integration
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_bulk_save_creates_agent_node_with_tasks_and_inline_surface(
    client, graph, py_tool
):
    task_a_temp_id = str(uuid.uuid4())
    task_b_temp_id = str(uuid.uuid4())

    payload = {
        "save_version": graph.save_version,
        "agent_node_list": [
            {
                "graph": graph.id,
                "node_name": "agent-node-bulk-save",
                "tasks": [
                    {
                        "temp_id": task_a_temp_id,
                        "name": "task-a",
                        "order": 0,
                    },
                    {
                        "temp_id": task_b_temp_id,
                        "name": "task-b",
                        "order": 1,
                        "context_task_temp_ids": [task_a_temp_id],
                    },
                ],
                "inline_surface": {
                    "instructions": "be concise",
                    "python_tools": [{"python_tool": py_tool.id, "mode": "allow"}],
                },
            },
        ],
    }

    response = client.post(f"/api/graphs/{graph.id}/save/", payload, format="json")

    assert response.status_code == 200, response.data

    node = AgentNode.objects.get(graph=graph, node_name="agent-node-bulk-save")
    task_a = AgentNodeTask.objects.get(agent_node=node, name="task-a")
    task_b = AgentNodeTask.objects.get(agent_node=node, name="task-b")
    assert list(task_b.context_tasks.values_list("id", flat=True)) == [task_a.id]

    inline = AgentInlineSurface.objects.get(agent_node=node)
    assert inline.instructions == "be concise"
    assert inline.python_tools.count() == 1

    detail_response = client.get(f"/api/graphs/{graph.id}/")
    assert detail_response.status_code == 200, detail_response.data
    agent_nodes = detail_response.data["agent_node_list"]
    assert len(agent_nodes) == 1
    assert {task["name"] for task in agent_nodes[0]["tasks"]} == {"task-a", "task-b"}


# ---------------------------------------------------------------------------
# 6b. Task ids must belong to the node being saved
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_bulk_save_rejects_stale_task_id_instead_of_failing_on_commit(
    client, graph, agent_node
):
    kept_task = AgentNodeTask.objects.create(
        agent_node=agent_node, name="kept", order=0
    )
    deleted_task = AgentNodeTask.objects.create(
        agent_node=agent_node, name="deleted", order=1
    )
    stale_id = deleted_task.id
    deleted_task.delete()

    payload = {
        "save_version": graph.save_version,
        "agent_node_list": [
            {
                "id": agent_node.id,
                "graph": graph.id,
                "node_name": agent_node.node_name,
                "tasks": [
                    {"id": stale_id, "name": "deleted", "order": 0},
                    {
                        "name": "after",
                        "order": 1,
                        "id": None,
                        "context_task_ids": [stale_id],
                    },
                ],
            },
        ],
    }

    response = client.post(f"/api/graphs/{graph.id}/save/", payload, format="json")

    assert response.status_code == 400, response.content
    assert str([stale_id]) in str(response.data)
    assert list(agent_node.tasks.values_list("id", flat=True)) == [kept_task.id]


@pytest.mark.django_db
def test_update_rejects_task_id_owned_by_another_agent_node(graph, agent_node):
    other_node = AgentNode.objects.create(graph=graph, node_name="agent-node-other")
    foreign_task = AgentNodeTask.objects.create(
        agent_node=other_node, name="foreign", order=0
    )

    data = {
        "tasks": [
            {"id": foreign_task.id, "name": "foreign", "order": 0},
        ]
    }

    serializer = _make_serializer(data, instance=agent_node)

    assert not serializer.is_valid()
    assert str([foreign_task.id]) in str(serializer.errors["tasks"])
    assert agent_node.tasks.count() == 0


@pytest.mark.django_db
def test_create_rejects_any_task_id(graph, org, org_request):
    data = {
        "graph": graph.pk,
        "node_name": "agent-node-create-with-id",
        "tasks": [{"id": 13, "name": "task-a", "order": 0}],
    }

    serializer = _make_serializer(
        data, context={"organization": org, "request": org_request}
    )

    assert not serializer.is_valid()
    assert str([13]) in str(serializer.errors["tasks"])


@pytest.mark.django_db
def test_update_resolves_context_links_by_id_and_temp_id(agent_node):
    existing_task = AgentNodeTask.objects.create(
        agent_node=agent_node, name="existing", order=0
    )
    new_temp_id = uuid.uuid4()
    data = {
        "tasks": [
            {"id": existing_task.id, "name": "existing", "order": 0},
            {"temp_id": str(new_temp_id), "name": "created", "order": 1},
            {
                "name": "last",
                "order": 2,
                "context_task_ids": [existing_task.id],
                "context_task_temp_ids": [str(new_temp_id)],
            },
        ]
    }

    serializer = _make_serializer(data, instance=agent_node)
    assert serializer.is_valid(), serializer.errors
    serializer.save()

    created_task = AgentNodeTask.objects.get(agent_node=agent_node, name="created")
    last_task = AgentNodeTask.objects.get(agent_node=agent_node, name="last")
    assert set(last_task.context_tasks.values_list("id", flat=True)) == {
        existing_task.id,
        created_task.id,
    }


# ---------------------------------------------------------------------------
# 7. AgentNodePayloadService.build_agent_node_data
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_build_agent_node_data_orders_tasks_and_resolves_context_to_names(
    agent_node, agent
):
    agent_node.agent_definition = agent
    agent_node.output_variable_path = "variables.result"
    agent_node.save()

    task_a = AgentNodeTask.objects.create(agent_node=agent_node, name="task-a", order=0)
    task_b = AgentNodeTask.objects.create(
        agent_node=agent_node, name="task-b", order=1, instructions="do b"
    )
    task_b.context_tasks.add(task_a)

    AgentInlineSurfaceService.apply(
        agent_node=agent_node,
        data={"instructions": "be concise"},
    )

    service = AgentNodePayloadService(ConverterService())
    data = service.build_agent_node_data(
        agent_node,
        node_name="agent-node-1 #1",
        graph_id=None,
        session_id=None,
        default_model_resolver=OrgDefaultModelResolver(None, roles=()),
    )

    assert data.node_name == "agent-node-1 #1"
    assert data.agent_definition is not None
    assert data.agent_definition.id == agent.id
    assert [task.name for task in data.tasks] == ["task-a", "task-b"]
    assert data.tasks[1].instructions == "do b"
    assert data.tasks[1].context_tasks == ["task-a"]
    assert data.tasks[0].context_tasks == []
    assert data.surface.instructions == "be concise"
    assert data.output_variable_path == "variables.result"


@pytest.mark.django_db
def test_build_agent_node_data_without_agent_definition_is_none(agent_node):
    service = AgentNodePayloadService(ConverterService())
    data = service.build_agent_node_data(
        agent_node,
        node_name="agent-node-1 #1",
        graph_id=None,
        session_id=None,
        default_model_resolver=OrgDefaultModelResolver(None, roles=()),
    )

    assert data.agent_definition is None
    assert data.tasks == []


# ---------------------------------------------------------------------------
# 7b. s3 pool is capped by GraphStorageFile when a graph_id is supplied
# ---------------------------------------------------------------------------


@pytest.fixture
def org_scoped_agent_node(db, org):
    org_scoped_graph = Graph.objects.create(name="agent-node-s3-pool-graph", org=org)
    return AgentNode.objects.create(
        graph=org_scoped_graph, node_name="agent-node-s3-pool"
    )


@pytest.fixture
def docs_folder(db, org):
    return StorageFile.objects.create(
        org=org, name="docs", path="docs/", item_type="folder"
    )


@pytest.fixture
def docs_file(db, org):
    return StorageFile.objects.create(
        org=org, name="a.pdf", path="docs/a.pdf", item_type="file"
    )


@pytest.mark.parametrize(
    ("granted", "attached", "pass_graph_id", "expected"),
    [
        ("storage_file", None, True, []),
        ("storage_file", "storage_file", True, ["storage_file"]),
        # Without a graph there is no ceiling: the surface grant decides alone.
        ("storage_file", None, False, ["storage_file"]),
        # A folder attached to the flow covers the files inside it...
        ("docs_file", "docs_folder", True, ["docs_file"]),
        # ...but a folder grant does not widen a single attached file.
        ("docs_folder", "docs_file", True, []),
    ],
    ids=["not-attached", "attached", "no-graph-no-ceiling", "file-inside-attached-folder", "folder-grant-over-attached-file"],
)
@pytest.mark.django_db
def test_agent_files_are_capped_by_what_the_flow_has_attached(
    org_scoped_agent_node, surface_a, storage_file, docs_folder, docs_file, granted, attached, pass_graph_id, expected
):
    files = {"storage_file": storage_file, "docs_folder": docs_folder, "docs_file": docs_file}
    if attached:
        GraphStorageFile.objects.create(graph=org_scoped_agent_node.graph, storage_file=files[attached])
    SurfaceStorageItem.objects.create(surface=surface_a, storage_file=files[granted], can_view="allow")
    org_scoped_agent_node.surface_list.set([surface_a])

    data = AgentNodePayloadService(ConverterService()).build_agent_node_data(
        org_scoped_agent_node,
        node_name="agent-node-s3-pool #1",
        graph_id=org_scoped_agent_node.graph_id if pass_graph_id else None,
        session_id=None,
        default_model_resolver=OrgDefaultModelResolver(None, roles=()),
    )

    assert [file.id for file in data.s3_files] == [files[key].pk for key in expected]


# ---------------------------------------------------------------------------
# 8. NodeSurfaceService.build_combined_surface uses the AgentInlineSurface serializer
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_build_combined_surface_uses_agent_inline_surface_serializer(agent_node):
    AgentInlineSurfaceService.apply(
        agent_node=agent_node,
        data={"instructions": "answer briefly"},
    )
    agent_node.refresh_from_db()

    combined = NodeSurfaceService.build_combined_surface(agent_node)

    assert combined["instructions"] == "answer briefly"
