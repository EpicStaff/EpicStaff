import pytest
from django.db import IntegrityError, transaction

from tables.models import (
    AudioTranscriptionNode,
    ClassificationDecisionTableNode,
    FileExtractorNode,
    Graph,
    NodeStorageAccessItem,
    NodeStorageAccessList,
    PythonCode,
    PythonNode,
    StorageFile,
    WebhookTriggerNode,
)
from tables.services.soft_delete import DeleteService
from tables.services.storage_service.db_sync import StorageFileSync

pytestmark = pytest.mark.django_db


@pytest.fixture
def graph(default_org):
    return Graph.objects.create(org=default_org, name="Reads files")


@pytest.fixture
def storage_file(default_org):
    StorageFileSync.on_upload(default_org.id, "docs/a.txt", size=1)
    return StorageFile.objects.get(org=default_org, path="docs/a.txt")


def _list_with(storage_file) -> NodeStorageAccessList:
    access_list = NodeStorageAccessList.objects.create()
    NodeStorageAccessItem.objects.create(access_list=access_list, storage_file=storage_file, can_view="allow")
    return access_list


def _code() -> PythonCode:
    return PythonCode.objects.create(code="def main(): pass")


# One node of each machine kind, with a list in every list field: (node, its list ids).
NODE_BUILDERS = {
    "python": lambda graph, file: PythonNode.objects.create(
        graph=graph, node_name="code", python_code=_code(), storage_access_list=_list_with(file)
    ),
    "webhook": lambda graph, file: WebhookTriggerNode.objects.create(
        graph=graph, node_name="hook", python_code=_code(), storage_access_list=_list_with(file)
    ),
    "file_extractor": lambda graph, file: FileExtractorNode.objects.create(
        graph=graph, node_name="extract", storage_access_list=_list_with(file)
    ),
    "audio": lambda graph, file: AudioTranscriptionNode.objects.create(
        graph=graph, node_name="audio", storage_access_list=_list_with(file)
    ),
    "classification_decision_table": lambda graph, file: ClassificationDecisionTableNode.objects.create(
        graph=graph,
        node_name="cdt",
        pre_storage_access_list=_list_with(file),
        post_storage_access_list=_list_with(file),
    ),
}


def test_list_rows_are_unique_per_file(storage_file):
    access_list = _list_with(storage_file)

    with pytest.raises(IntegrityError), transaction.atomic():
        NodeStorageAccessItem.objects.create(access_list=access_list, storage_file=storage_file)

    other_list = NodeStorageAccessList.objects.create()
    NodeStorageAccessItem.objects.create(access_list=other_list, storage_file=storage_file)
    assert NodeStorageAccessItem.objects.filter(storage_file=storage_file).count() == 2


def test_node_delete_removes_its_list_and_rows(graph, storage_file, django_capture_on_commit_callbacks):
    node = NODE_BUILDERS["python"](graph, storage_file)
    access_list_id = node.storage_access_list_id

    with django_capture_on_commit_callbacks(execute=True):
        DeleteService.delete(node)
    assert NodeStorageAccessItem.objects.filter(access_list_id=access_list_id).exists()

    with django_capture_on_commit_callbacks(execute=True):
        PythonNode.all_objects.get(pk=node.pk).delete()

    assert not NodeStorageAccessList.objects.filter(pk=access_list_id).exists()
    assert not NodeStorageAccessItem.objects.filter(access_list_id=access_list_id).exists()


def test_bulk_node_delete_removes_lists(graph, storage_file, django_capture_on_commit_callbacks):
    nodes = [build(graph, storage_file) for build in NODE_BUILDERS.values()]
    kept = NODE_BUILDERS["python"](Graph.objects.create(org=graph.org, name="Other"), storage_file)

    with django_capture_on_commit_callbacks(execute=True):
        for node in nodes:
            # The same queryset delete as GraphBulkSaveService._execute_deletions.
            type(node).objects.filter(id=node.id, graph=graph).delete()

    assert list(NodeStorageAccessList.objects.values_list("id", flat=True)) == [kept.storage_access_list_id]
    assert list(NodeStorageAccessItem.objects.values_list("access_list_id", flat=True)) == [
        kept.storage_access_list_id
    ]


def test_binning_a_file_removes_node_rows_for_good(default_org, graph, storage_file):
    StorageFileSync.on_upload(default_org.id, "docs/b.txt", size=1)
    sibling = StorageFile.objects.get(org=default_org, path="docs/b.txt")
    node = NODE_BUILDERS["python"](graph, storage_file)
    NodeStorageAccessItem.objects.create(access_list=node.storage_access_list, storage_file=sibling)

    StorageFileSync.on_soft_delete(default_org.id, "docs/a.txt", user=None)

    assert StorageFile.all_objects.filter(pk=storage_file.pk, active=False).exists()
    assert list(node.storage_access_list.storage_items.values_list("storage_file_id", flat=True)) == [sibling.pk]


def test_cdt_has_two_independent_lists(graph, storage_file):
    StorageFileSync.on_upload(graph.org_id, "docs/b.txt", size=1)
    other_file = StorageFile.objects.get(org=graph.org, path="docs/b.txt")
    node = NODE_BUILDERS["classification_decision_table"](graph, storage_file)
    NodeStorageAccessItem.objects.create(access_list=node.post_storage_access_list, storage_file=other_file)

    node.refresh_from_db()
    assert node.pre_storage_access_list_id != node.post_storage_access_list_id
    assert set(node.pre_storage_access_list.storage_items.values_list("storage_file_id", flat=True)) == {
        storage_file.pk
    }
    assert set(node.post_storage_access_list.storage_items.values_list("storage_file_id", flat=True)) == {
        storage_file.pk,
        other_file.pk,
    }
