"""API tests for GraphViewSet bulk delete, through BulkDeleteActionMixin.

Covers the response the client reads (deleted_ids / deletable_ids /
not_found_ids / skipped / usage), `?dry_run=` as a query parameter, and the
permission-aware `in_use_restricted` guard — a Graph embedded as a subgraph
elsewhere is only deletable if the requester can see the Flow that embeds it.
The guard applies identically to bulk_delete and single destroy.

The id-list rules (empty, over 500, junk items) are pinned by
tests/serializer_tests/test_bulk_id_list_field.py; duplicates and the recorded
deleter by tests/services_tests/test_graph_delete_service.py.
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from tables.models import Graph
from tables.models.graph_models import SubGraphNode
from rbac.models import Organization
from rbac.models.enums import Permission, ResourceType
from tests.api_tests.bulk_delete_helpers import custom_role_client, org_admin_client
from tests.error_envelope import details_by_attr, error_codes, error_text


@pytest.fixture
def org_a(db):
    return Organization.objects.create(name="Org A")


@pytest.fixture
def org_b(db):
    return Organization.objects.create(name="Org B")


def _graph(org, name="g"):
    return Graph.objects.create(name=name, metadata={"nodes": [], "edges": []}, org=org)


def _deleter_without_read(django_user_model, org, email):
    # DELETE on FLOWS, but no READ: can call the action but cannot see the
    # parent Flow that embeds the graph as a subgraph.
    return custom_role_client(
        django_user_model, org, email, **{ResourceType.FLOWS: Permission.DELETE}
    )


def _child_embedded_in_a_parent(org):
    parent = _graph(org, "parent")
    child = _graph(org, "child")
    node = SubGraphNode.objects.create(graph=parent, subgraph=child)
    return parent, child, node


@pytest.mark.django_db
def test_bulk_delete_happy_path(django_user_model, org_a):
    client = org_admin_client(django_user_model, org_a, "admin@example.com")
    g1, g2 = _graph(org_a, "g1"), _graph(org_a, "g2")

    resp = client.post("/api/graphs/bulk-delete/", {"ids": [g1.id, g2.id]}, format="json")

    assert resp.status_code == 200, resp.data
    assert resp.data["deleted_count"] == 2
    assert sorted(resp.data["deleted_ids"]) == sorted([g1.id, g2.id])
    assert resp.data["not_found_ids"] == []
    assert resp.data["skipped"] == []
    assert not Graph.objects.filter(id__in=[g1.id, g2.id]).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("in_other_org", [True, False], ids=["other-org", "nonexistent"])
def test_bulk_delete_reports_another_orgs_id_as_not_found(
    django_user_model, org_a, org_b, in_other_org
):
    client = org_admin_client(django_user_model, org_a, "admin@example.com")
    missing_id = _graph(org_b, "other").id if in_other_org else 999_999

    resp = client.post("/api/graphs/bulk-delete/", {"ids": [missing_id]}, format="json")

    assert resp.status_code == 207, resp.data
    assert resp.data["not_found_ids"] == [missing_id]
    assert resp.data["deleted_ids"] == []
    assert Graph.objects.filter(id=missing_id).exists() is in_other_org


@pytest.mark.django_db
def test_bulk_delete_without_delete_permission_forbidden(django_user_model, org_a):
    # READ-only on FLOWS: can list/retrieve graphs but not delete them.
    client = custom_role_client(
        django_user_model,
        org_a,
        "viewer@example.com",
        **{ResourceType.FLOWS: Permission.READ},
    )
    g = _graph(org_a, "g")

    resp = client.post("/api/graphs/bulk-delete/", {"ids": [g.id]}, format="json")

    assert resp.status_code == 403
    assert Graph.objects.filter(id=g.id).exists()


@pytest.mark.django_db
def test_bulk_delete_subgraph_usage_visible_proceeds(django_user_model, org_a):
    client = org_admin_client(django_user_model, org_a, "admin@example.com")
    _, child, node = _child_embedded_in_a_parent(org_a)

    resp = client.post("/api/graphs/bulk-delete/", {"ids": [child.id]}, format="json")

    assert resp.status_code == 200, resp.data
    assert resp.data["deleted_ids"] == [child.id]
    assert not Graph.objects.filter(id=child.id).exists()
    node.refresh_from_db()
    assert node.subgraph_id is None


@pytest.mark.django_db
def test_bulk_delete_subgraph_usage_hidden_blocked(django_user_model, org_a):
    client = _deleter_without_read(django_user_model, org_a, "deleter@example.com")
    _, child, _ = _child_embedded_in_a_parent(org_a)

    resp = client.post("/api/graphs/bulk-delete/", {"ids": [child.id]}, format="json")

    assert resp.status_code == 207, resp.data
    assert resp.data["skipped"] == [{"id": child.id, "reason": "in_use_restricted"}]
    assert resp.data["deleted_ids"] == []
    assert Graph.objects.filter(id=child.id).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("query", "body_extra"),
    [
        ("", {"dry_run": True}),
        ("?dry_run=notabool", {}),
        ("?dry_run", {}),
        ("?dry_run=", {}),
        ("?dry_run=true&dry_run=false", {}),
    ],
    ids=["dry-run-in-body", "not-a-boolean", "bare-flag", "blank", "repeated"],
)
def test_a_malformed_dry_run_is_rejected_and_deletes_nothing(
    django_user_model, org_a, query, body_extra
):
    """A misplaced, typoed, blank or repeated flag must never be read as False and executed."""
    client = org_admin_client(django_user_model, org_a, "admin@example.com")
    graph = _graph(org_a, "graph")

    resp = client.post(
        f"/api/graphs/bulk-delete/{query}", {"ids": [graph.id], **body_extra}, format="json"
    )

    assert resp.status_code == 400, resp.data
    assert Graph.objects.filter(id=graph.id).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("value", "deleted"),
    [("TRUE", False), ("false", True)],
    ids=["true-in-any-case-previews", "explicit-false-deletes"],
)
def test_bulk_delete_dry_run_reads_true_and_false(django_user_model, org_a, value, deleted):
    client = org_admin_client(django_user_model, org_a, "admin@example.com")
    graph = _graph(org_a, "graph")

    resp = client.post(
        f"/api/graphs/bulk-delete/?dry_run={value}", {"ids": [graph.id]}, format="json"
    )

    assert resp.status_code == 200, resp.data
    assert resp.data["dry_run"] is not deleted
    assert Graph.objects.filter(id=graph.id).exists() is not deleted


@pytest.mark.django_db
def test_bulk_delete_dry_run_shows_visible_usage(django_user_model, org_a):
    client = org_admin_client(django_user_model, org_a, "admin@example.com")
    parent, child, _ = _child_embedded_in_a_parent(org_a)

    resp = client.post(
        "/api/graphs/bulk-delete/?dry_run=true", {"ids": [child.id]}, format="json"
    )

    assert resp.status_code == 200, resp.data
    assert resp.data["deletable_ids"] == [child.id]
    assert resp.data["deleted_ids"] == []
    assert resp.data["deleted_count"] == 0
    assert Graph.objects.filter(id=child.id).exists()
    usage = resp.data["usage"][str(child.id)]
    assert usage["blocked"] is False
    flows_usage = usage["by_resource_type"][0]
    assert flows_usage["resource_type"] == "flows"
    assert flows_usage["visible_count"] == 1
    assert flows_usage["visible_sample"] == [
        {"resource_type": "flows", "id": parent.id, "name": parent.name}
    ]


@pytest.mark.django_db
def test_bulk_delete_dry_run_still_blocks_hidden_usage(django_user_model, org_a):
    # dry_run doesn't relax the in_use_restricted guard — it only skips the
    # actual delete for ids that would otherwise be allowed through.
    client = _deleter_without_read(django_user_model, org_a, "deleter3@example.com")
    _, child, _ = _child_embedded_in_a_parent(org_a)

    resp = client.post(
        "/api/graphs/bulk-delete/?dry_run=true", {"ids": [child.id]}, format="json"
    )

    assert resp.status_code == 200, resp.data
    assert resp.data["skipped"] == [{"id": child.id, "reason": "in_use_restricted"}]
    assert resp.data["deleted_ids"] == []
    assert resp.data["deletable_ids"] == []
    assert Graph.objects.filter(id=child.id).exists()
    # Blocked ids still get a usage entry, but visibility is binary per org:
    # a caller without FLOWS:READ learns nothing about what is hiding.
    usage = resp.data["usage"][str(child.id)]
    assert usage["blocked"] is True
    flows_usage = usage["by_resource_type"][0]
    assert flows_usage["visible_count"] == 0
    assert flows_usage["visible_sample"] == []


@pytest.mark.django_db
@pytest.mark.parametrize("by_uuid", [False, True], ids=["by-id", "by-uuid"])
def test_single_destroy_subgraph_usage_hidden_blocked(django_user_model, org_a, by_uuid):
    # Same guard on the single-object destroy paths, so the block can't be
    # bypassed by deleting one-by-one.
    client = _deleter_without_read(django_user_model, org_a, "deleter2@example.com")
    _, child, _ = _child_embedded_in_a_parent(org_a)
    url = f"/api/graphs/uuid/{child.uuid}/" if by_uuid else f"/api/graphs/{child.id}/"

    resp = client.delete(url)

    assert resp.status_code == 403, resp.data
    assert resp.data["errors"][0]["code"] == "in_use_restricted"
    assert Graph.objects.filter(id=child.id).exists()


@pytest.mark.django_db
def test_delete_by_uuid_of_a_missing_graph_is_404(django_user_model, org_a):
    client = org_admin_client(django_user_model, org_a, "admin-uuid@example.com")

    resp = client.delete("/api/graphs/uuid/00000000-0000-0000-0000-000000000000/")

    assert resp.status_code == 404, resp.data
    assert error_codes(resp.data) == ["graph_not_found"]
    assert details_by_attr(resp.data) == {None: ["Provided graph does not exist"]}


@pytest.mark.django_db
def test_delete_by_uuid_of_another_orgs_graph_is_the_same_404(django_user_model, org_a, org_b):
    client = org_admin_client(django_user_model, org_a, "admin-uuid-cross@example.com")
    other = _graph(org_b, "other")

    foreign = client.delete(f"/api/graphs/uuid/{other.uuid}/")
    missing = client.delete("/api/graphs/uuid/00000000-0000-0000-0000-000000000000/")

    assert foreign.status_code == missing.status_code == 404
    assert foreign.content == missing.content
    assert Graph.objects.filter(id=other.id).exists()


@pytest.mark.django_db
def test_delete_by_uuid_with_a_malformed_uuid_is_400_on_the_uuid(django_user_model, org_a):
    client = org_admin_client(django_user_model, org_a, "admin-uuid-bad@example.com")

    # Matches the route's 36 hex-or-dash characters but is no UUID.
    resp = client.delete(f"/api/graphs/uuid/{'-' * 36}/")

    assert resp.status_code == 400, resp.data
    assert error_codes(resp.data) == ["invalid"]
    assert details_by_attr(resp.data) == {"graph_uuid": ["Invalid graph UUID format"]}


@pytest.mark.django_db
def test_single_destroy_locks_the_row_it_checks(django_user_model, org_a):
    """Check and delete share one transaction and a row lock, as bulk does.

    Without the lock, a reference committed between the usage check and the
    delete would be silently nulled by the cascade.
    """
    client = org_admin_client(django_user_model, org_a, "admin@example.com")
    g = _graph(org_a, "g")

    with CaptureQueriesContext(connection) as queries:
        resp = client.delete(f"/api/graphs/{g.id}/")

    assert resp.status_code == 204, resp.data
    statements = [query["sql"] for query in queries.captured_queries]
    first_graph_lock = next(
        index
        for index, sql in enumerate(statements)
        if "FOR UPDATE" in sql and '"tables_graph"' in sql
    )
    # The usage read filters on `subgraph_id`; get_object() also prefetches the
    # graph's own subgraph nodes, which filters on `graph_id` and is not a check.
    first_usage_read = next(
        index
        for index, sql in enumerate(statements)
        if '"tables_subgraphnode"."subgraph_id" IN' in sql
    )
    # DeleteService locks the row itself later, so only the lock taken before the
    # usage read is the one that makes the check stable.
    assert first_graph_lock < first_usage_read
