"""API tests for GraphVersionViewSet bulk delete, through BulkDeleteActionMixin.

The mixin's generic cases (unknown and duplicate ids, empty list) are pinned in
test_graph_bulk_delete.py and test_bulk_delete_id_validation.py; this file covers
what is specific to graph versions: deletion, org scoping, permission, dry run.
"""

import pytest

from tables.models import Graph, GraphVersion
from rbac.models import Organization
from rbac.models.enums import Permission, ResourceType
from tests.api_tests.bulk_delete_helpers import custom_role_client, org_admin_client

URL = "/api/graph-versions/bulk-delete/"


@pytest.fixture
def org_a(db):
    return Organization.objects.create(name="Org A")


@pytest.fixture
def org_b(db):
    return Organization.objects.create(name="Org B")


def _version(org, name="v1"):
    graph = Graph.objects.create(name=f"g-{name}", metadata={"nodes": [], "edges": []}, org=org)
    return GraphVersion.objects.create(graph=graph, org=org, name=name, snapshot={})


@pytest.mark.django_db
def test_bulk_delete_deletes_the_versions(django_user_model, org_a):
    client = org_admin_client(django_user_model, org_a, "admin@example.com")
    v1, v2 = _version(org_a, "v1"), _version(org_a, "v2")

    resp = client.post(URL, {"ids": [v1.id, v2.id]}, format="json")

    assert resp.status_code == 200, resp.data
    assert resp.data["deleted_count"] == 2
    assert sorted(resp.data["deleted_ids"]) == sorted([v1.id, v2.id])
    # Same key set as every other entity, though a version can never be blocked.
    assert resp.data["skipped"] == []
    assert resp.data["usage"] == {}
    assert not GraphVersion.objects.filter(id__in=[v1.id, v2.id]).exists()


@pytest.mark.django_db
def test_bulk_delete_of_another_orgs_version_is_not_found(django_user_model, org_a, org_b):
    client = org_admin_client(django_user_model, org_a, "admin@example.com")
    other_version = _version(org_b, "other")

    resp = client.post(URL, {"ids": [other_version.id]}, format="json")

    assert resp.status_code == 207, resp.data
    assert resp.data["not_found_ids"] == [other_version.id]
    assert resp.data["deleted_ids"] == []
    assert GraphVersion.objects.filter(id=other_version.id).exists()


@pytest.mark.django_db
def test_bulk_delete_without_delete_permission_forbidden(django_user_model, org_a):
    client = custom_role_client(
        django_user_model,
        org_a,
        "viewer@example.com",
        **{ResourceType.FLOWS: Permission.READ},
    )
    version = _version(org_a)

    resp = client.post(URL, {"ids": [version.id]}, format="json")

    assert resp.status_code == 403
    assert GraphVersion.objects.filter(id=version.id).exists()


@pytest.mark.django_db
def test_bulk_delete_dry_run_does_not_delete(django_user_model, org_a):
    client = org_admin_client(django_user_model, org_a, "admin@example.com")
    version = _version(org_a)

    resp = client.post(f"{URL}?dry_run=true", {"ids": [version.id]}, format="json")

    assert resp.status_code == 200, resp.data
    assert resp.data["dry_run"] is True
    assert resp.data["deleted_ids"] == []
    assert resp.data["deletable_ids"] == [version.id]
    assert resp.data["usage"] == {str(version.id): {"blocked": False, "by_resource_type": []}}
    assert GraphVersion.objects.filter(id=version.id).exists()
