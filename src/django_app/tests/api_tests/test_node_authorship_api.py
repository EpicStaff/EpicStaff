import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient

from rbac.models import OrganizationUser
from tables.models.graph_models import (
    GraphNote,
    PythonNode,
    ScheduleTriggerNode,
    StartNode,
)
from tests.fixtures import *  # noqa: F401,F403
from tests.user_summary_helpers import expected_user_summary

_PYTHON_CODE_DATA = {"code": "def main(): return 42", "entrypoint": "main", "libraries": []}


@pytest.fixture
def editor(db, default_org, org_admin_role):
    user = get_user_model().objects.create_user(
        email="node-editor@example.com", password="EditorStrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=default_org, role=org_admin_role)
    return user


@pytest.fixture
def editor_client(editor, default_org) -> APIClient:
    client = APIClient()
    client.force_authenticate(user=editor)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(default_org.id))
    return client


def _list_url(basename: str) -> str:
    return reverse(f"{basename}-list")


def _detail_url(basename: str, pk: int) -> str:
    return reverse(f"{basename}-detail", args=[pk])


def _author_id(model, pk: int) -> int | None:
    return model._base_manager.values_list("created_by_id", flat=True).get(pk=pk)


# ---- REST create and update ----


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("basename", "model", "body"),
    [
        ("graphnote", GraphNote, {"content": "hello", "metadata": {}}),
        ("startnode", StartNode, {"variables": {}}),
    ],
)
def test_create_stamps_acting_user_and_shows_author(
    auth_client, regular_user, graph, basename, model, body
):
    response = auth_client.post(_list_url(basename), {"graph": graph.id, **body}, format="json")

    assert response.status_code == status.HTTP_201_CREATED, response.content
    assert _author_id(model, response.data["id"]) == regular_user.id
    assert response.data["created_by"] == expected_user_summary(regular_user)


@pytest.mark.django_db
def test_created_by_in_create_body_is_ignored(auth_client, regular_user, editor, graph):
    response = auth_client.post(
        _list_url("graphnote"),
        {"graph": graph.id, "content": "spoof", "metadata": {}, "created_by": editor.id},
        format="json",
    )

    assert response.status_code == status.HTTP_201_CREATED, response.content
    assert _author_id(GraphNote, response.data["id"]) == regular_user.id


@pytest.mark.django_db
@pytest.mark.parametrize("authored", [False, True], ids=["unauthored", "authored"])
def test_update_never_changes_the_author(authored, editor_client, editor, regular_user, graph):
    author = regular_user if authored else None
    note = GraphNote.objects.create(graph=graph, content="note", created_by=author)

    response = editor_client.patch(
        _detail_url("graphnote", note.pk),
        {"content": "edited", "created_by": editor.id},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _author_id(GraphNote, note.pk) == (regular_user.id if authored else None)


def _python_node(graph, python_code):
    return PythonNode.objects.create(graph=graph, python_code=python_code, node_name="py")


# ---- graph bulk save ----


def _save_url(graph_id: int) -> str:
    return reverse("graphs-save-flow", args=[graph_id])


@pytest.mark.django_db
def test_bulk_save_create_stamps_acting_user(auth_client, regular_user, graph):
    payload = {
        "save_version": graph.save_version,
        "graph_note_list": [{"graph": graph.id, "content": "bulk", "metadata": {}}],
        "start_node_list": [{"graph": graph.id, "variables": {}}],
        "python_node_list": [{"graph": graph.id, "python_code": _PYTHON_CODE_DATA}],
        "schedule_trigger_node_list": [{"graph": graph.id, "node_name": "nightly"}],
    }

    response = auth_client.post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    for model in (GraphNote, StartNode, PythonNode, ScheduleTriggerNode):
        authors = set(model.objects.filter(graph=graph).values_list("created_by_id", flat=True))
        assert authors == {regular_user.id}, model.__name__


@pytest.mark.django_db
def test_bulk_save_update_leaves_unauthored_unauthored_and_keeps_authored(
    editor_client, editor, regular_user, graph, python_code
):
    unauthored_note = GraphNote.objects.create(graph=graph, content="free")
    authored_note = GraphNote.objects.create(
        graph=graph, content="owned", created_by=regular_user
    )
    unauthored_python = _python_node(graph, python_code)
    payload = {
        "save_version": graph.save_version,
        "graph_note_list": [
            {"id": unauthored_note.id, "graph": graph.id, "content": "a", "metadata": {}},
            {
                "id": authored_note.id,
                "graph": graph.id,
                "content": "b",
                "metadata": {},
                "created_by": editor.id,
            },
        ],
        "python_node_list": [
            {
                "id": unauthored_python.id,
                "graph": graph.id,
                "node_name": "renamed",
                "python_code": _PYTHON_CODE_DATA,
            }
        ],
    }

    response = editor_client.post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _author_id(GraphNote, unauthored_note.pk) is None
    assert _author_id(GraphNote, authored_note.pk) == regular_user.id
    assert _author_id(PythonNode, unauthored_python.pk) is None
    assert GraphNote.objects.get(pk=unauthored_note.pk).content == "a"
    assert GraphNote.objects.get(pk=authored_note.pk).content == "b"
