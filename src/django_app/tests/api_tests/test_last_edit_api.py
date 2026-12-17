from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from agents.models import AgentDefinition
from rbac.authorship import record_last_edit, record_last_edits
from rbac.identity.api_keys.principals import SystemServicePrincipal
from rbac.models import OrganizationUser, ResourceLastEdit
from tables.import_export.enums import EntityType
from tables.import_export.permissions import ExportAccessPolicy
from tables.import_export.registry import entity_registry
from tables.import_export.services.export_service import ExportService
from tables.models import (
    GraphNote,
    Label,
    StorageFile,
    WebhookTrigger,
)
from realtime.models import OpenAIRealtimeConfig
from ai_models.models import EmbeddingConfig
from tables.models.graph_models import ConditionGroup, DecisionTableNode, Edge, PythonNode
from tables.models.knowledge_models import SourceCollection
from tables.models.python_models import PythonCode
from tests.fixtures import *  # noqa: F401,F403
from tests.user_summary_helpers import expected_user_summary
from tools.models import PythonCodeTool
from utils import exception_handler

PREVIOUS_EDIT_AT = timezone.now() - timedelta(days=1)


@pytest.fixture
def colleague(db, default_org, org_admin_role):
    user = get_user_model().objects.create_user(
        email="last-edit-colleague@example.com", password="ColleagueStrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=default_org, role=org_admin_role)
    return user


@pytest.fixture
def colleague_client(colleague, default_org) -> APIClient:
    client = APIClient()
    client.force_authenticate(user=colleague)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(default_org.id))
    return client


@pytest.fixture
def note(graph, regular_user) -> GraphNote:
    note = GraphNote.objects.create(graph=graph, content="note", metadata={"x": 1})
    record_last_edit(note, regular_user, edited_at=PREVIOUS_EDIT_AT)
    return note


def _last_edit_of(instance) -> ResourceLastEdit | None:
    return ResourceLastEdit.objects.filter(
        content_type=ContentType.objects.get_for_model(instance), object_id=instance.pk
    ).first()


def _assert_fields_show(data: dict, user) -> None:
    assert data["last_edited_by"] == expected_user_summary(user)
    assert data["last_edited_at"] is not None


# ---- REST create / update ----


@pytest.mark.django_db
def test_create_records_creator_and_returns_last_edit(auth_client, regular_user, graph):
    response = auth_client.post(
        reverse("graphnote-list"),
        {"graph": graph.id, "content": "hello", "metadata": {}},
        format="json",
    )

    assert response.status_code == status.HTTP_201_CREATED, response.content
    last_edit = _last_edit_of(GraphNote.objects.get(pk=response.data["id"]))
    assert last_edit.edited_by_id == regular_user.id
    assert timezone.now() - last_edit.edited_at < timedelta(minutes=1)
    _assert_fields_show(response.data, regular_user)


@pytest.mark.django_db
def test_patch_by_other_user_replaces_last_edit_of_node_and_graph(colleague_client, colleague, note):
    response = colleague_client.patch(
        reverse("graphnote-detail", args=[note.pk]), {"content": "edited"}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    last_edit = _last_edit_of(note)
    assert last_edit.edited_by_id == colleague.id
    assert last_edit.edited_at > PREVIOUS_EDIT_AT
    _assert_fields_show(response.data, colleague)
    # A single-node write is also an edit of the node's flow.
    assert _last_edit_of(note.graph).edited_by_id == colleague.id


@pytest.mark.django_db
def test_patch_of_json_key_named_id_is_an_edit(colleague_client, colleague, graph, python_code):
    node = PythonNode.objects.create(
        graph=graph, python_code=python_code, node_name="py", input_map={"id": "a"}
    )
    record_last_edit(node, SystemServicePrincipal(), edited_at=PREVIOUS_EDIT_AT)

    response = colleague_client.patch(
        reverse("pythonnode-detail", args=[node.pk]), {"input_map": {"id": "b"}}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _last_edit_of(node).edited_by_id == colleague.id


@pytest.mark.django_db
def test_graph_patch_records_editor_only_when_changed(
    colleague_client, colleague, regular_user, graph
):
    record_last_edit(graph, regular_user, edited_at=PREVIOUS_EDIT_AT)
    url = reverse("graphs-detail", args=[graph.pk])

    unchanged = colleague_client.patch(
        url, {"name": graph.name, "save_version": graph.save_version}, format="json"
    )
    assert unchanged.status_code == status.HTTP_200_OK, unchanged.content
    assert _last_edit_of(graph).edited_by_id == regular_user.id

    graph.refresh_from_db()
    renamed = colleague_client.patch(
        url, {"name": "renamed", "save_version": graph.save_version}, format="json"
    )
    assert renamed.status_code == status.HTTP_200_OK, renamed.content
    assert _last_edit_of(graph).edited_by_id == colleague.id
    _assert_fields_show(renamed.data, colleague)


# ---- decision table: condition groups are written outside the serializer ----


@pytest.fixture
def decision_table(graph, regular_user) -> DecisionTableNode:
    node = DecisionTableNode.objects.create(graph=graph, node_name="decide")
    ConditionGroup.objects.create(
        decision_table_node=node, group_name="g1", group_type="simple", order=0
    )
    record_last_edit(node, regular_user, edited_at=PREVIOUS_EDIT_AT)
    return node


def _group_payload(expression: str | None) -> list[dict]:
    return [{"group_name": "g1", "group_type": "simple", "order": 0, "expression": expression}]


@pytest.mark.django_db
def test_decision_table_same_groups_recreated_is_not_edit(
    colleague_client, regular_user, decision_table
):
    response = colleague_client.patch(
        reverse("decisiontablenode-detail", args=[decision_table.pk]),
        {"condition_groups": _group_payload(None)},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _last_edit_of(decision_table).edited_by_id == regular_user.id


# ---- read endpoints carry the fields ----


@pytest.mark.django_db
def test_node_list_and_detail_carry_last_edit(auth_client, regular_user, note):
    listed = auth_client.get(reverse("graphnote-list"))
    detail = auth_client.get(reverse("graphnote-detail", args=[note.pk]))

    assert listed.status_code == status.HTTP_200_OK
    listed_notes = listed.data["results"] if "results" in listed.data else listed.data
    _assert_fields_show(next(item for item in listed_notes if item["id"] == note.pk), regular_user)
    _assert_fields_show(detail.data, regular_user)


@pytest.mark.django_db
def test_graph_detail_and_lists_carry_last_edit(auth_client, regular_user, graph, note):
    record_last_edit(graph, regular_user)

    detail = auth_client.get(reverse("graphs-detail", args=[graph.pk]))
    light = auth_client.get(reverse("graphs-light-list"))

    assert detail.status_code == status.HTTP_200_OK, detail.content
    _assert_fields_show(detail.data, regular_user)
    _assert_fields_show(detail.data["graph_note_list"][0], regular_user)
    light_graphs = light.data["results"] if "results" in light.data else light.data
    _assert_fields_show(next(item for item in light_graphs if item["id"] == graph.pk), regular_user)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("basename", "model", "name_field"),
    [
        ("embeddingconfig", EmbeddingConfig, "custom_name"),
        ("openairealtimeconfig", OpenAIRealtimeConfig, "custom_name"),
        ("webhooktrigger", WebhookTrigger, "path"),
    ],
    ids=["embedding-config", "openai-realtime-config", "webhook-trigger"],
)
def test_patch_resending_unchanged_values_and_created_at_records_nothing(
    colleague_client, regular_user, default_org, basename, model, name_field
):
    row = model.objects.create(org=default_org, **{name_field: "unchanged-row"})
    record_last_edit(row, regular_user, edited_at=PREVIOUS_EDIT_AT)

    response = colleague_client.patch(
        reverse(f"{basename}-detail", args=[row.pk]),
        {name_field: "unchanged-row", "created_at": "2001-01-01T00:00:00Z"},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert ResourceLastEdit.objects.count() == 1
    last_edit = _last_edit_of(row)
    assert last_edit.edited_by_id == regular_user.id
    assert last_edit.edited_at == PREVIOUS_EDIT_AT


@pytest.mark.django_db
def test_label_change_on_built_in_tool_records_nothing(auth_client, default_org):
    tool = PythonCodeTool.objects.create(
        name="built-in-tool",
        description="shared",
        built_in=True,
        python_code=PythonCode.objects.create(code="def main(): return 1", entrypoint="main"),
    )
    label = Label.objects.create(name="mine", org=default_org, scope=Label.Scope.TOOL)

    response = auth_client.patch(
        reverse("pythoncodetool-detail", args=[tool.pk]), {"labels": [label.id]}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["labels"] == [label.id]
    assert _last_edit_of(tool) is None
    assert response.data["last_edited_by"] is None


@pytest.mark.django_db
def test_agent_definition_create_patch_and_list_carry_last_edit(
    auth_client, colleague_client, regular_user, colleague
):
    created = auth_client.post(
        reverse("agentdefinition-list"), {"name": "last-edit-agent"}, format="json"
    )
    assert created.status_code == status.HTTP_201_CREATED, created.content
    _assert_fields_show(created.data, regular_user)
    definition = AgentDefinition.objects.get(pk=created.data["id"])

    unchanged = colleague_client.patch(
        reverse("agentdefinition-detail", args=[definition.pk]),
        {"name": "last-edit-agent"},
        format="json",
    )
    assert unchanged.status_code == status.HTTP_200_OK, unchanged.content
    assert unchanged.data["last_edited_by"] == expected_user_summary(regular_user)

    edited = colleague_client.patch(
        reverse("agentdefinition-detail", args=[definition.pk]),
        {"description": "now described"},
        format="json",
    )
    assert edited.status_code == status.HTTP_200_OK, edited.content
    _assert_fields_show(edited.data, colleague)

    listed = auth_client.get(reverse("agentdefinition-list"))
    listed_definitions = listed.data["results"] if "results" in listed.data else listed.data
    _assert_fields_show(
        next(item for item in listed_definitions if item["id"] == definition.pk), colleague
    )


@pytest.mark.django_db
def test_storage_files_listing_carries_last_edit(auth_client, regular_user, default_org):
    storage_file = StorageFile.objects.create(org=default_org, path="docs/a.txt", name="a.txt")
    record_last_edit(storage_file, regular_user)

    response = auth_client.get(reverse("storage-files-by-ids"), {"ids": str(storage_file.id)})

    assert response.status_code == status.HTTP_200_OK, response.content
    _assert_fields_show(response.data[0], regular_user)


@pytest.mark.django_db
def test_collection_list_and_detail_carry_last_edit(auth_client, regular_user, default_org):
    collection = SourceCollection.objects.create(collection_name="docs", org=default_org)
    record_last_edit(collection, regular_user)

    listed = auth_client.get(reverse("sourcecollection-list"))
    detail = auth_client.get(reverse("sourcecollection-detail", args=[collection.pk]))

    assert listed.status_code == status.HTTP_200_OK, listed.content
    listed_collections = listed.data["results"] if "results" in listed.data else listed.data
    _assert_fields_show(
        next(item for item in listed_collections if item["collection_id"] == collection.pk),
        regular_user,
    )
    _assert_fields_show(detail.data, regular_user)


@pytest.mark.django_db
def test_resource_without_last_edit_returns_nulls(auth_client, graph):
    note = GraphNote.objects.create(graph=graph, content="never recorded")

    response = auth_client.get(reverse("graphnote-detail", args=[note.pk]))

    assert response.data["last_edited_by"] is None
    assert response.data["last_edited_at"] is None


# ---- export ----


def _keys_anywhere(value) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {key for item in value.values() for key in _keys_anywhere(item)}
    if isinstance(value, list):
        return {key for item in value for key in _keys_anywhere(item)}
    return set()


@pytest.mark.django_db
def test_graph_export_carries_no_last_edit_data(regular_user, graph, note):
    record_last_edit(graph, regular_user)

    exported = (
        ExportService(entity_registry)
        .export_entities(
            EntityType.GRAPH,
            [graph.pk],
            org_id=graph.org_id,
            policy=ExportAccessPolicy.for_user(regular_user, graph.org_id),
        )
        .data
    )

    assert not {"last_edited_by", "last_edited_at", "last_edits", "edited_by"} & _keys_anywhere(
        exported
    )


# ---- a failed write leaves no last edit ----


@pytest.mark.django_db
def test_failed_decision_table_write_rolls_back_last_edit(
    colleague_client, regular_user, decision_table, monkeypatch
):
    # With DEBUG on, the exception handler renders nothing and the error propagates;
    # the 500 envelope is what production answers.
    monkeypatch.setattr(exception_handler, "DEBUG", False)
    duplicate_groups = _group_payload("a > 1") + _group_payload("a > 2")

    response = colleague_client.patch(
        reverse("decisiontablenode-detail", args=[decision_table.pk]),
        {"node_name": "renamed", "condition_groups": duplicate_groups},
        format="json",
    )

    assert response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
    assert response.json() == {
        "type": "server_error",
        "errors": [
            {"code": "unknown", "detail": "Internal server error.", "attr": None, "context": None}
        ],
    }

    assert DecisionTableNode.objects.get(pk=decision_table.pk).node_name == "decide"
    last_edit = _last_edit_of(decision_table)
    assert last_edit.edited_by_id == regular_user.id
    assert last_edit.edited_at == PREVIOUS_EDIT_AT


# ---- single-node writes also edit the node's graph ----


@pytest.fixture
def placed_note(graph, regular_user) -> GraphNote:
    note = GraphNote.objects.create(
        graph=graph,
        content="placed",
        metadata={"position": {"x": 1, "y": 1}, "color": "#fff", "size": {"width": 10}},
    )
    record_last_edits([note, graph], regular_user, edited_at=PREVIOUS_EDIT_AT)
    return note


def _assert_previous(instance, user) -> None:
    last_edit = _last_edit_of(instance)
    assert last_edit.edited_by_id == user.id, type(instance).__name__
    assert last_edit.edited_at == PREVIOUS_EDIT_AT, type(instance).__name__


@pytest.mark.django_db
def test_single_node_move_edits_graph_not_node(
    colleague_client, colleague, regular_user, graph, placed_note
):
    response = colleague_client.patch(
        reverse("graphnote-detail", args=[placed_note.pk]),
        {"metadata": {"position": {"x": 50, "y": 1}, "color": "#fff", "size": {"width": 10}}},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    _assert_previous(placed_note, regular_user)
    assert _last_edit_of(graph).edited_by_id == colleague.id


@pytest.mark.django_db
def test_single_node_appearance_or_no_op_patch_records_nothing(
    colleague_client, regular_user, graph, placed_note
):
    url = reverse("graphnote-detail", args=[placed_note.pk])

    recolored = colleague_client.patch(
        url,
        {"metadata": {"position": {"x": 1, "y": 1}, "color": "#000", "size": {"width": 99}}},
        format="json",
    )
    unchanged = colleague_client.patch(url, {"content": "placed"}, format="json")

    assert recolored.status_code == unchanged.status_code == status.HTTP_200_OK
    _assert_previous(placed_note, regular_user)
    _assert_previous(graph, regular_user)


@pytest.mark.django_db
def test_single_node_create_and_delete_edit_graph(colleague_client, colleague, graph, regular_user):
    record_last_edit(graph, regular_user, edited_at=PREVIOUS_EDIT_AT)

    created = colleague_client.post(
        reverse("graphnote-list"), {"graph": graph.id, "content": "new", "metadata": {}}, format="json"
    )
    assert created.status_code == status.HTTP_201_CREATED, created.content
    assert _last_edit_of(graph).edited_by_id == colleague.id

    record_last_edit(graph, regular_user, edited_at=PREVIOUS_EDIT_AT)
    deleted = colleague_client.delete(reverse("graphnote-detail", args=[created.data["id"]]))

    assert deleted.status_code == status.HTTP_204_NO_CONTENT, deleted.content
    last_edit = _last_edit_of(graph)
    assert last_edit.edited_by_id == colleague.id
    assert last_edit.edited_at > PREVIOUS_EDIT_AT


@pytest.mark.django_db
def test_edge_endpoints_edit_graph_except_waypoints(
    colleague_client, colleague, regular_user, graph, placed_note, python_code
):
    python_node = PythonNode.objects.create(graph=graph, python_code=python_code, node_name="py")
    record_last_edit(graph, regular_user, edited_at=PREVIOUS_EDIT_AT)

    created = colleague_client.post(
        reverse("edge-list"),
        {
            "graph": graph.id,
            "start_node_id": placed_note.id,
            "end_node_id": python_node.id,
            "metadata": {},
        },
        format="json",
    )
    assert created.status_code == status.HTTP_201_CREATED, created.content
    assert _last_edit_of(graph).edited_by_id == colleague.id

    record_last_edit(graph, regular_user, edited_at=PREVIOUS_EDIT_AT)
    rerouted = colleague_client.patch(
        reverse("edge-detail", args=[created.data["id"]]),
        {"metadata": {"waypoints": [{"x": 3, "y": 4}]}},
        format="json",
    )
    assert rerouted.status_code == status.HTTP_200_OK, rerouted.content
    _assert_previous(graph, regular_user)

    deleted = colleague_client.delete(reverse("edge-detail", args=[created.data["id"]]))
    assert deleted.status_code == status.HTTP_204_NO_CONTENT
    assert not Edge.objects.filter(pk=created.data["id"]).exists()
    assert _last_edit_of(graph).edited_by_id == colleague.id


@pytest.mark.django_db
def test_decision_table_view_change_edits_node_and_graph(
    colleague_client, colleague, graph, decision_table
):
    response = colleague_client.patch(
        reverse("decisiontablenode-detail", args=[decision_table.pk]),
        {"condition_groups": _group_payload("a > 5")},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _last_edit_of(decision_table).edited_by_id == colleague.id
    assert _last_edit_of(graph).edited_by_id == colleague.id
    _assert_fields_show(response.data, colleague)
