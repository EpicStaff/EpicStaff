"""
Integration tests for the InlineSurface model family.

Covers:
- CASCADE behavior: deleting TaskNode removes InlineSurface + content + config rows
- TaskNode.content_hash unaffected by inline surface create/delete (hash covers
  local fields only — InlineSurface is a reverse relation, not a local field)
- `tasknodes/` API: nested inline_surface with three-way write semantics
  (omitted = untouched, null = delete, object = create-or-sync)
"""

from __future__ import annotations

import pytest
from agents.models import (
    InlineSurface,
    InlineSurfaceKnowledge,
    InlineSurfaceNaiveSearchConfig,
    InlineSurfacePythonTool,
    ToolMode,
)
from tables.models.graph_models import Graph, StorageFile, TaskNode
from tables.models.knowledge_models.collection_models import (
    BaseRagType,
    SourceCollection,
)
from tables.models.mcp_models import McpTool
from tables.models.python_models import PythonCode, PythonCodeTool
from rbac.models import Organization


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def org(default_org):
    """Aliased to `default_org` (defined below) rather than a separate
    Organization: the API tests further down mix these model-section
    fixtures (`py_tool`, `mcp_tool`, `naive_collection`, ...) with the
    API-section fixtures (`api_graph`, `api_storage_file`, ...), and both
    must resolve to the same org as `client`'s active-org header for those
    payloads to validate."""
    return default_org


@pytest.fixture
def graph(db, org):
    return Graph.objects.create(name="inline-surface-graph", org=org)


@pytest.fixture
def task_node(db, graph):
    return TaskNode.objects.create(graph=graph, node_name="inline-surface-task")


@pytest.fixture
def py_tool(db, org):
    code = PythonCode.objects.create(code="def main(): pass")
    return PythonCodeTool.objects.create(
        org=org,
        name="inline-surface-py-tool",
        description="test",
        python_code=code,
    )


@pytest.fixture
def mcp_tool(db, org):
    return McpTool.objects.create(
        org=org, name="inline-mcp", transport="http://localhost/sse", tool_name="tool_a"
    )


@pytest.fixture
def storage_file(db, org):
    return StorageFile.objects.create(org=org, name="file-a", path="a/file.txt")


@pytest.fixture
def naive_collection(db, org):
    coll = SourceCollection.objects.create(collection_name="inline-naive-coll", org=org)
    BaseRagType.objects.create(
        rag_type=BaseRagType.RagType.NAIVE,
        source_collection=coll,
    )
    return coll


@pytest.fixture
def graph_collection(db, org):
    coll = SourceCollection.objects.create(collection_name="inline-graph-coll", org=org)
    BaseRagType.objects.create(
        rag_type=BaseRagType.RagType.GRAPH,
        source_collection=coll,
    )
    return coll


@pytest.fixture
def inline_surface(db, task_node):
    return InlineSurface.objects.create(task_node=task_node)


# ---------------------------------------------------------------------------
# API fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def client(auth_client):
    """`auth_client` (conftest) is authenticated as a member of `default_org`
    and sends its id as the active-org header. `default_org` below overrides
    the conftest fixture of the same name for this module, so `auth_client`'s
    membership resolves against that same org, keeping it consistent with
    `api_graph`/`api_storage_file`."""
    return auth_client


@pytest.fixture
def default_org(db):
    from tables.constants.organization_constants import DEFAULT_ORGANIZATION_NAME

    return Organization.objects.get_or_create(name=DEFAULT_ORGANIZATION_NAME)[0]


@pytest.fixture
def api_graph(db, default_org):
    return Graph.objects.create(name="inline-surface-api-graph", org=default_org)


@pytest.fixture
def api_storage_file(db, default_org):
    return StorageFile.objects.create(
        org=default_org, name="api-file-a", path="a/api-file.txt"
    )


# ---------------------------------------------------------------------------
# CASCADE behavior
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_deleting_task_node_cascades_inline_surface_and_content_rows(
    task_node, inline_surface, py_tool, naive_collection
):
    InlineSurfacePythonTool.objects.create(
        inline_surface=inline_surface, python_tool=py_tool, mode=ToolMode.ALLOW
    )
    knowledge = InlineSurfaceKnowledge.objects.create(
        inline_surface=inline_surface, collection=naive_collection
    )
    InlineSurfaceNaiveSearchConfig.objects.create(surface_knowledge=knowledge)

    inline_surface_id = inline_surface.pk
    knowledge_id = knowledge.pk

    task_node.delete()

    assert not InlineSurface.objects.filter(pk=inline_surface_id).exists()
    assert not InlineSurfacePythonTool.objects.filter(
        inline_surface_id=inline_surface_id
    ).exists()
    assert not InlineSurfaceKnowledge.objects.filter(pk=knowledge_id).exists()
    assert not InlineSurfaceNaiveSearchConfig.objects.filter(
        surface_knowledge_id=knowledge_id
    ).exists()


# ---------------------------------------------------------------------------
# tasknodes/ API — nested inline_surface
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_post_with_full_inline_payload_returns_201_and_creates_rows(
    client, org, api_graph, py_tool, mcp_tool, api_storage_file, naive_collection
):
    py_tool_b_code = PythonCode.objects.create(code="def main(): pass")
    py_tool_b = PythonCodeTool.objects.create(
        org=org,
        name="inline-surface-py-tool-b",
        description="test",
        python_code=py_tool_b_code,
    )

    response = client.post(
        "/api/tasknodes/",
        {
            "graph": api_graph.pk,
            "node_name": "inline-full-payload",
            "inline_surface": {
                "instructions": "be concise",
                "python_tools": [
                    {"python_tool": py_tool.pk, "mode": "allow"},
                    {"python_tool": py_tool_b.pk, "mode": "deny"},
                ],
                "mcp_tools": [{"mcp_tool": mcp_tool.pk, "mode": "allow"}],
                "storage_items": [
                    {"storage_file": api_storage_file.pk, "can_view": "allow"}
                ],
                "knowledge": [
                    {
                        "collection": naive_collection.pk,
                        "naive_search_config": {
                            "search_limit": 7,
                            "similarity_threshold": "0.40",
                        },
                    }
                ],
            },
        },
        format="json",
    )

    assert response.status_code == 201, response.data
    inline_data = response.data["inline_surface"]
    assert inline_data["instructions"] == "be concise"
    assert len(inline_data["python_tools"]) == 2
    assert len(inline_data["mcp_tools"]) == 1
    assert len(inline_data["storage_items"]) == 1
    assert len(inline_data["knowledge"]) == 1
    assert inline_data["knowledge"][0]["naive_search_config"]["search_limit"] == 7

    node = TaskNode.objects.get(node_name="inline-full-payload")
    inline = InlineSurface.objects.get(task_node=node)
    assert inline.python_tools.count() == 2
    assert inline.mcp_tools.count() == 1
    assert inline.storage_items.count() == 1
    assert inline.knowledge.count() == 1


@pytest.mark.django_db
def test_patch_inline_surface_null_deletes_everything(
    client, api_graph, py_tool, naive_collection
):
    node = TaskNode.objects.create(graph=api_graph, node_name="inline-patch-null")
    inline = InlineSurface.objects.create(task_node=node)
    InlineSurfacePythonTool.objects.create(
        inline_surface=inline, python_tool=py_tool, mode=ToolMode.ALLOW
    )
    knowledge = InlineSurfaceKnowledge.objects.create(
        inline_surface=inline, collection=naive_collection
    )
    InlineSurfaceNaiveSearchConfig.objects.create(surface_knowledge=knowledge)

    response = client.patch(
        f"/api/tasknodes/{node.pk}/",
        {"inline_surface": None},
        format="json",
    )

    assert response.status_code == 200, response.data
    assert response.data["inline_surface"] is None
    assert not InlineSurface.objects.filter(task_node=node).exists()
    assert not InlineSurfacePythonTool.objects.filter(
        inline_surface_id=inline.pk
    ).exists()
    assert not InlineSurfaceNaiveSearchConfig.objects.filter(
        surface_knowledge_id=knowledge.pk
    ).exists()


@pytest.mark.django_db
def test_patch_inline_surface_object_fully_replaces(
    client, api_graph, py_tool, mcp_tool
):
    node = TaskNode.objects.create(graph=api_graph, node_name="inline-patch-replace")
    inline = InlineSurface.objects.create(task_node=node, instructions="old")
    old_entry = InlineSurfacePythonTool.objects.create(
        inline_surface=inline, python_tool=py_tool, mode=ToolMode.ALLOW
    )

    response = client.patch(
        f"/api/tasknodes/{node.pk}/",
        {
            "inline_surface": {
                "instructions": "new",
                "mcp_tools": [{"mcp_tool": mcp_tool.pk, "mode": "deny"}],
            }
        },
        format="json",
    )

    assert response.status_code == 200, response.data
    inline.refresh_from_db()
    assert inline.instructions == "new"
    assert not InlineSurfacePythonTool.objects.filter(pk=old_entry.pk).exists()
    assert inline.python_tools.count() == 0
    assert inline.mcp_tools.count() == 1


@pytest.mark.django_db
def test_content_hash_unchanged_across_inline_create_edit_clear_via_api(
    client, api_graph, py_tool
):
    node = TaskNode.objects.create(graph=api_graph, node_name="inline-hash")
    hash_before = node.content_hash

    create_response = client.patch(
        f"/api/tasknodes/{node.pk}/",
        {
            "inline_surface": {
                "python_tools": [{"python_tool": py_tool.pk, "mode": "allow"}]
            }
        },
        format="json",
    )
    assert create_response.status_code == 200, create_response.data
    node.refresh_from_db()
    assert node.content_hash == hash_before

    edit_response = client.patch(
        f"/api/tasknodes/{node.pk}/",
        {"inline_surface": {"instructions": "edited"}},
        format="json",
    )
    assert edit_response.status_code == 200, edit_response.data
    node.refresh_from_db()
    assert node.content_hash == hash_before

    clear_response = client.patch(
        f"/api/tasknodes/{node.pk}/",
        {"inline_surface": None},
        format="json",
    )
    assert clear_response.status_code == 200, clear_response.data
    node.refresh_from_db()
    assert node.content_hash == hash_before


@pytest.mark.parametrize(
    ("inline_surface", "field"),
    [
        (lambda f: {"python_tools": [{"python_tool": f["py_tool"].pk, "mode": "allow"}, {"python_tool": f["py_tool"].pk, "mode": "deny"}]}, "python_tools"),
        (lambda f: {"knowledge": [{"collection": f["graph_collection"].pk, "naive_search_config": {"search_limit": 5, "similarity_threshold": "0.30"}}]}, "knowledge"),
    ],
    ids=["python-tool-twice", "naive-config-on-graph-collection"],
)
@pytest.mark.django_db
def test_invalid_inline_surface_is_refused_under_its_own_key(
    client, api_graph, py_tool, graph_collection, inline_surface, field
):
    """Errors nest under `inline_surface`, apart from the catalog `surface_list` path, and nothing is saved."""
    response = client.post(
        "/api/tasknodes/",
        {"graph": api_graph.pk, "node_name": "inline-invalid", "inline_surface": inline_surface(locals())},
        format="json",
    )

    assert response.status_code == 400, response.data
    attrs = [item["attr"] for item in response.data["errors"]]
    assert attrs
    assert all(attr.startswith(f"inline_surface.{field}") for attr in attrs), attrs
    assert not TaskNode.objects.filter(node_name="inline-invalid").exists()


@pytest.mark.parametrize("method", ["patch", "put"])
@pytest.mark.django_db
def test_omitting_inline_surface_leaves_it_untouched(client, api_graph, method):
    """PUT omission is treated like PATCH omission (not an implicit delete), so a
    full update from a client that does not send the key keeps the inline surface."""
    node = TaskNode.objects.create(graph=api_graph, node_name="inline-keep")
    InlineSurface.objects.create(task_node=node, instructions="keep me")

    response = getattr(client, method)(
        f"/api/tasknodes/{node.pk}/",
        {"graph": api_graph.pk, "node_name": "inline-keep", "instructions": "updated task instructions"},
        format="json",
    )

    assert response.status_code == 200, response.data
    node.refresh_from_db()
    assert node.inline_surface.instructions == "keep me"
