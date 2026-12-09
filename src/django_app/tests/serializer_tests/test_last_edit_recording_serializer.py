from datetime import timedelta

import pytest
from django.contrib.contenttypes.models import ContentType
from django.utils import timezone
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory

from rbac.authorship import (
    LAST_EDIT_TRACKER_CONTEXT_KEY,
    AuthorStampingSerializerMixin,
    LastEditTracker,
    record_last_edit,
)
from rbac.identity.api_keys.principals import SystemServicePrincipal
from rbac.models import ResourceLastEdit
from tables.models import Graph, GraphNote, Label
from tables.serializers.model_serializers.graph_serializers import GraphNoteSerializer

from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.user_summary_helpers import expected_user_summary

PREVIOUS_EDIT_AT = timezone.now() - timedelta(days=1)


class GraphNoteWriteSerializer(AuthorStampingSerializerMixin, serializers.ModelSerializer):
    class Meta:
        model = GraphNote
        fields = ["id", "graph", "content", "metadata", "created_by"]


class GraphNoteBodySuperSerializer(GraphNoteWriteSerializer):
    def create(self, validated_data):
        return super().create(validated_data)

    def update(self, instance, validated_data):
        return super().update(instance, validated_data)


class GraphNoteBodySuperChildSerializer(GraphNoteBodySuperSerializer):
    def create(self, validated_data):
        return super().create(validated_data)

    def update(self, instance, validated_data):
        return super().update(instance, validated_data)


class LabelWriteSerializer(AuthorStampingSerializerMixin, serializers.ModelSerializer):
    class Meta:
        model = Label
        fields = ["id", "name", "org", "created_by"]


LAYOUTS = [
    GraphNoteWriteSerializer,
    GraphNoteBodySuperSerializer,
    GraphNoteBodySuperChildSerializer,
]
LAYOUT_IDS = ["mixin-only", "body-super", "body-super-child"]


@pytest.fixture
def editor(db, django_user_model):
    return django_user_model.objects.create_user(
        email="serializer-editor@example.com", password="StrongPass123!"
    )


@pytest.fixture
def previous_editor(db, django_user_model):
    return django_user_model.objects.create_user(
        email="serializer-previous-editor@example.com", password="StrongPass123!"
    )


@pytest.fixture
def acme_graph(acme):
    return Graph.objects.create(name="serializer-last-edit-flow", org=acme)


@pytest.fixture
def note(acme_graph, previous_editor):
    note = GraphNote.objects.create(
        graph=acme_graph, content="note", metadata={"position": {"x": 1, "y": 1}, "color": "#fff"}
    )
    record_last_edit(note, previous_editor, edited_at=PREVIOUS_EDIT_AT)
    return note


def _context_for(user):
    request = Request(APIRequestFactory().post("/"))
    request.user = user
    return {"request": request}


def _last_edit_of(instance) -> ResourceLastEdit | None:
    return ResourceLastEdit.objects.filter(
        content_type=ContentType.objects.get_for_model(instance), object_id=instance.pk
    ).first()


@pytest.mark.django_db
@pytest.mark.parametrize("serializer_class", LAYOUTS, ids=LAYOUT_IDS)
def test_update_that_changes_content_records_editor(serializer_class, note, editor):
    serializer = serializer_class(
        note, data={"content": "edited"}, partial=True, context=_context_for(editor)
    )
    serializer.is_valid(raise_exception=True)

    serializer.save()

    last_edit = _last_edit_of(note)
    assert last_edit.edited_by_id == editor.id
    assert last_edit.edited_at > PREVIOUS_EDIT_AT


@pytest.mark.django_db
def test_no_op_update_of_authored_resource_records_nothing(acme_graph, editor, previous_editor):
    authored = GraphNote.objects.create(
        graph=acme_graph, content="note", created_by=previous_editor
    )
    record_last_edit(authored, previous_editor, edited_at=PREVIOUS_EDIT_AT)
    authored = GraphNote.objects.get(pk=authored.pk)
    serializer = GraphNoteSerializer(
        authored, data={"content": "note"}, partial=True, context=_context_for(editor)
    )
    serializer.is_valid(raise_exception=True)

    serializer.save()

    last_edit = _last_edit_of(authored)
    assert last_edit.edited_by_id == previous_editor.id
    assert last_edit.edited_at == PREVIOUS_EDIT_AT


@pytest.mark.django_db
def test_system_principal_records_time_without_editor(acme_graph):
    serializer = GraphNoteWriteSerializer(
        data={"graph": acme_graph.id, "content": "system", "metadata": {}},
        context=_context_for(SystemServicePrincipal()),
    )
    serializer.is_valid(raise_exception=True)

    created = serializer.save()

    last_edit = _last_edit_of(created)
    assert last_edit.edited_by_id is None
    assert last_edit.edited_at is not None


@pytest.mark.django_db
def test_write_without_request_uses_explicit_author(acme_graph, editor):
    serializer = GraphNoteWriteSerializer(
        data={"graph": acme_graph.id, "content": "explicit", "metadata": {}}
    )
    serializer.is_valid(raise_exception=True)

    created = serializer.save(created_by=editor)

    assert _last_edit_of(created).edited_by_id == editor.id


@pytest.mark.django_db
def test_write_without_any_acting_user_records_nothing(acme_graph):
    serializer = GraphNoteWriteSerializer(
        data={"graph": acme_graph.id, "content": "anonymous", "metadata": {}}
    )
    serializer.is_valid(raise_exception=True)

    created = serializer.save()

    assert _last_edit_of(created) is None


@pytest.mark.django_db
def test_untracked_model_records_nothing(acme, editor):
    serializer = LabelWriteSerializer(
        data={"name": "untracked", "org": acme.id}, context=_context_for(editor)
    )
    serializer.is_valid(raise_exception=True)

    serializer.save()

    assert not ResourceLastEdit.objects.exists()


@pytest.mark.django_db
def test_shared_tracker_records_only_on_finish(note, editor):
    tracker = LastEditTracker(editor)
    context = {**_context_for(editor), LAST_EDIT_TRACKER_CONTEXT_KEY: tracker}
    serializer = GraphNoteWriteSerializer(
        note, data={"content": "tracked"}, partial=True, context=context
    )
    serializer.is_valid(raise_exception=True)
    serializer.save()
    # A write made outside the serializer before finish() is part of the comparison.
    GraphNote.objects.filter(pk=note.pk).update(content="changed-later")

    assert _last_edit_of(note).edited_at == PREVIOUS_EDIT_AT
    tracker.finish()

    assert _last_edit_of(note).edited_by_id == editor.id
    assert _last_edit_of(note.graph).edited_by_id == editor.id


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("metadata", "graph_edited"),
    [
        ({"position": {"x": 5, "y": 5}, "color": "#000"}, True),
        ({"position": {"x": 1, "y": 1}, "color": "#000", "size": {"width": 9}}, False),
    ],
    ids=["position-edits-only-the-owner-graph", "appearance-edits-nothing"],
)
def test_node_metadata_change_is_not_a_node_edit(
    metadata, graph_edited, note, editor, previous_editor
):
    tracker = LastEditTracker(editor)
    context = {**_context_for(editor), LAST_EDIT_TRACKER_CONTEXT_KEY: tracker}
    serializer = GraphNoteWriteSerializer(
        note, data={"metadata": metadata}, partial=True, context=context
    )
    serializer.is_valid(raise_exception=True)
    serializer.save()
    tracker.finish()

    assert GraphNote.objects.get(pk=note.pk).metadata == metadata
    assert _last_edit_of(note).edited_by_id == previous_editor.id
    graph_last_edit = _last_edit_of(note.graph)
    assert (graph_last_edit.edited_by_id if graph_last_edit else None) == (
        editor.id if graph_edited else None
    )


@pytest.mark.django_db
def test_list_render_never_mixes_rows(acme_graph, editor, previous_editor):
    first = GraphNote.objects.create(graph=acme_graph, content="first")
    second = GraphNote.objects.create(graph=acme_graph, content="second")
    record_last_edit(first, editor)
    record_last_edit(second, previous_editor)

    data = GraphNoteSerializer([first, second], many=True).data

    assert [row["last_edited_by"] for row in data] == [
        expected_user_summary(editor),
        expected_user_summary(previous_editor),
    ]
