"""GraphVersionViewSet over HTTP: save, list, rename, bin and restore a version.

Create-flow-from-version naming is pinned in test_graph_copy_name_org_scope.py;
the tie-safe list order and the `all` action in test_graph_version_list_ordering.py.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from rbac.models import Organization
from tables.models import Graph, GraphVersion
from tests.fixtures import *  # noqa: F401,F403


@pytest.fixture
def make_graph_version(auth_client, graph):
    """Create a GraphVersion through the API and return response.data."""

    def _make(*, name="test-version", description="", graph_obj=None):
        target = graph_obj or graph
        payload = {"graph_id": target.id, "name": name}
        if description:
            payload["description"] = description
        response = auth_client.post(reverse("graph-versions-list"), payload, format="json")
        assert response.status_code == status.HTTP_201_CREATED, response.content
        return response.data

    return _make


def _restore(auth_client, version_id, save_version, query=""):
    return auth_client.post(
        reverse("graph-versions-restore", args=[version_id]) + query,
        {"save_version": save_version},
        format="json",
    )


@pytest.mark.django_db
def test_create_version_stores_it_and_returns_its_fields(auth_client, graph):
    response = auth_client.post(
        reverse("graph-versions-list"),
        {"graph_id": graph.id, "name": "v1", "description": "first"},
        format="json",
    )

    assert response.status_code == status.HTTP_201_CREATED, response.content
    assert response.data["graph_id"] == graph.id
    assert response.data["name"] == "v1"
    assert response.data["description"] == "first"
    version = GraphVersion.objects.get(id=response.data["id"])
    assert (version.name, version.description, version.graph_id) == ("v1", "first", graph.id)


@pytest.mark.django_db
def test_create_version_of_another_orgs_flow_is_refused_like_a_missing_flow(auth_client):
    foreign_graph = Graph.objects.create(
        name="foreign-flow", org=Organization.objects.create(name="Foreign Org")
    )

    response = auth_client.post(
        reverse("graph-versions-list"),
        {"graph_id": foreign_graph.id, "name": "stolen"},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    [error] = response.json()["errors"]
    assert (error["code"], error["attr"]) == ("does_not_exist", "graph_id")
    assert not GraphVersion.all_objects.filter(graph=foreign_graph).exists()


@pytest.mark.django_db
def test_list_versions_filters_by_graph_id(auth_client, graph, make_graph_version):
    other_graph = Graph.objects.create(name="other", org=graph.org)
    main_version = make_graph_version(name="v-main")
    make_graph_version(name="v-other", graph_obj=other_graph)

    response = auth_client.get(reverse("graph-versions-list"), {"graph_id": graph.id})

    assert response.status_code == status.HTTP_200_OK, response.content
    assert [item["id"] for item in response.data["results"]] == [main_version["id"]]


@pytest.mark.django_db
def test_patch_version_updates_name_and_description(auth_client, make_graph_version):
    version_id = make_graph_version(name="original", description="old desc")["id"]

    response = auth_client.patch(
        reverse("graph-versions-detail", args=[version_id]),
        {"name": "renamed", "description": "new desc"},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    version = GraphVersion.objects.get(id=version_id)
    assert (version.name, version.description) == ("renamed", "new desc")


@pytest.mark.django_db
def test_delete_version_moves_it_to_the_recycle_bin(auth_client, make_graph_version):
    version_id = make_graph_version(name="to-delete")["id"]
    detail_url = reverse("graph-versions-detail", args=[version_id])

    delete_response = auth_client.delete(detail_url)
    get_response = auth_client.get(detail_url)

    assert delete_response.status_code == status.HTTP_204_NO_CONTENT, delete_response.content
    assert get_response.status_code == status.HTTP_404_NOT_FOUND, get_response.content
    assert GraphVersion.all_objects.get(id=version_id).soft_deleted_at is not None


@pytest.mark.django_db
def test_restore_bumps_the_flow_save_version_without_a_backup(
    auth_client, graph, make_graph_version
):
    version_id = make_graph_version(name="snap")["id"]
    graph.refresh_from_db()
    save_version_before = graph.save_version

    response = _restore(auth_client, version_id, save_version_before)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["restored"] is True
    assert response.data["graph_id"] == graph.id
    assert response.data["auto_backup_version_id"] is None
    graph.refresh_from_db()
    assert graph.save_version == save_version_before + 1


@pytest.mark.django_db
def test_restore_with_backup_saves_a_version_of_the_current_flow(
    auth_client, graph, make_graph_version
):
    version_id = make_graph_version(name="snap-for-backup")["id"]
    graph.refresh_from_db()

    response = _restore(auth_client, version_id, graph.save_version, "?backup=true")

    assert response.status_code == status.HTTP_200_OK, response.content
    backup = GraphVersion.objects.get(id=response.data["auto_backup_version_id"])
    assert backup.graph_id == graph.id
    assert backup.id != version_id


@pytest.mark.django_db
def test_restore_with_stale_save_version_is_409_and_saves_no_backup(
    auth_client, graph, make_graph_version
):
    version_id = make_graph_version(name="for-stale-restore")["id"]
    Graph.objects.filter(pk=graph.pk).update(save_version=50)
    versions_before = GraphVersion.objects.filter(graph=graph).count()

    response = _restore(auth_client, version_id, 1, "?backup=true")

    assert response.status_code == status.HTTP_409_CONFLICT, response.content
    assert GraphVersion.objects.filter(graph=graph).count() == versions_before
    graph.refresh_from_db()
    assert graph.save_version == 50
