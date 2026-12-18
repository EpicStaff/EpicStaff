"""Flow files: one row per file per flow, holding only List, View, Edit and Delete bits,
and every node field that picks rows is known to the file-access code."""

import pytest
from django.apps import apps
from django.db import IntegrityError, transaction

from rbac.models.enums import Permission
from tables.models import (
    AudioTranscriptionNode,
    ClassificationDecisionTableNode,
    FileExtractorNode,
    Graph,
    GraphStorageFilePermission,
    PythonNode,
    StorageFile,
    WebhookTriggerNode,
)
from tables.services.machine_file_access.flow_files import NODE_FILE_ACCESS_SLOTS
from tables.services.storage_service.db_sync import StorageFileSync

ALL_FOUR = Permission.LIST | Permission.READ | Permission.UPDATE | Permission.DELETE


@pytest.fixture
def flow(default_org):
    return Graph.objects.create(org=default_org, name="Reads a file")


@pytest.fixture
def storage_file(default_org):
    StorageFileSync.on_upload(default_org.id, "a.txt", size=1)
    return StorageFile.objects.get(org=default_org, path="a.txt")


@pytest.mark.django_db
def test_a_file_has_one_row_per_flow(flow, storage_file):
    GraphStorageFilePermission.objects.create(graph=flow, storage_file=storage_file, permissions=ALL_FOUR)

    with pytest.raises(IntegrityError), transaction.atomic():
        GraphStorageFilePermission.objects.create(
            graph=flow, storage_file=storage_file, permissions=Permission.READ
        )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "permissions",
    [Permission.CREATE, Permission.READ | Permission.EXPORT, Permission.READ | 256],
    ids=["create", "read_and_export", "read_and_an_unknown_bit"],
)
def test_a_bit_outside_list_read_update_delete_is_refused(flow, storage_file, permissions):
    with pytest.raises(IntegrityError), transaction.atomic():
        GraphStorageFilePermission.objects.create(
            graph=flow, storage_file=storage_file, permissions=int(permissions)
        )


def test_every_node_field_picking_flow_files_is_a_file_access_slot():
    # A pick field missing from NODE_FILE_ACCESS_SLOTS would be saved, copied, locked and
    # turned into run credentials by nobody: its code would run with picks no check saw.
    pick_fields = {
        (model, field.name)
        for model in apps.get_models()
        for field in model._meta.many_to_many
        if field.related_model is GraphStorageFilePermission
    }
    slots = [(model, slot) for model, model_slots in NODE_FILE_ACCESS_SLOTS.items() for slot in model_slots]

    assert pick_fields == {
        (PythonNode, "graph_storage_file_permissions"),
        (WebhookTriggerNode, "graph_storage_file_permissions"),
        (FileExtractorNode, "graph_storage_file_permissions"),
        (AudioTranscriptionNode, "graph_storage_file_permissions"),
        (ClassificationDecisionTableNode, "pre_graph_storage_file_permissions"),
        (ClassificationDecisionTableNode, "post_graph_storage_file_permissions"),
    }
    assert sorted((model.__name__, slot.pick_field) for model, slot in slots) == sorted(
        (model.__name__, field_name) for model, field_name in pick_fields
    )
    assert {(model, slot.pick_field) for model, slot in slots if slot.view_only} == {
        (FileExtractorNode, "graph_storage_file_permissions"),
        (AudioTranscriptionNode, "graph_storage_file_permissions"),
    }
