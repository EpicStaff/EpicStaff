"""A node's file access lists on the wire: `[{storage_file, can_list, can_view, can_edit, can_delete}]`."""

from agents.models.surface_models import StorageAccess
from agents.serializers.surface_serializers import (
    SurfaceStorageItemListSerializer,
    SurfaceStorageItemWriteSerializer,
    _HiddenStorageFileReadsAsNullMixin,
)
from django.db import transaction
from rest_framework import serializers
from tables.models.graph_models import Graph
from tables.serializers.utils.reference_names import ReferenceNamesSerializerMixin
from tables.services.machine_file_access.ceiling import _ceiling_for_request
from tables.services.machine_file_access.node_lists import (
    _prepare_node_lists,
    _take_node_lists,
    _write_node_lists,
)
from tables.services.machine_file_access.rows import _FLAG_NAMES
from tables.services.machine_file_access.stored_rows import (
    _STORED_NODE_ROWS_CONTEXT_KEY,
    _StoredNodeRows,
)


class _StorageAccessRowsSerializer(SurfaceStorageItemListSerializer):
    """The rows of one of a node's lists; a node without the list has none."""

    def get_attribute(self, instance):
        access_list = getattr(instance, self.source_attrs[0])
        return [] if access_list is None else access_list.storage_items.all()


class _StorageAccessItemSerializer(
    _HiddenStorageFileReadsAsNullMixin,
    ReferenceNamesSerializerMixin,
    SurfaceStorageItemWriteSerializer,
):
    """One row: a file or folder and what the machine may do with it.

    A file the caller cannot view reads as null and shows its name in `reference_names`;
    starting to reference a file needs View on it.
    """

    reference_name_fields = {"storage_file": "file"}

    class Meta:
        list_serializer_class = _StorageAccessRowsSerializer


# The one flag a File Extractor or Audio node may set.
_VIEW_FLAG = "can_view"


class _ViewOnlyStorageAccessItemSerializer(_StorageAccessItemSerializer):
    """A row of a File Extractor or Audio node, which may only read: every other flag stays unset."""

    class Meta:
        list_serializer_class = _StorageAccessRowsSerializer

    def validate(self, attrs):
        set_flags = sorted(
            name
            for name in _FLAG_NAMES
            if name != _VIEW_FLAG and attrs.get(name, StorageAccess.UNSET) != StorageAccess.UNSET
        )
        if set_flags:
            raise serializers.ValidationError(
                dict.fromkeys(set_flags, "This node can only view files.")
            )
        return attrs


def _storage_access_rows_field(list_field: str, *, view_only: bool = False):
    """The serializer field of one of a node's lists, named like the node's list field."""
    item_serializer = (
        _ViewOnlyStorageAccessItemSerializer if view_only else _StorageAccessItemSerializer
    )
    return item_serializer(many=True, required=False, source=f"{list_field}.storage_items")


class _StorageAccessListsSerializerMixin:
    """Saves a node's file access lists with the node, under the delegation ceiling.

    Every write path of a node saves through its serializer (its viewset, the flow bulk
    save, the classification table service), so the check cannot be skipped. A list left
    out of the data is unchanged. A serializer that writes the node itself calls
    `_take_storage_access_lists` before and `_write_storage_access_lists` after.
    """

    def create(self, validated_data):
        with self._node_transaction():
            incoming = self._take_storage_access_lists(None, validated_data)
            node = super().create(validated_data)
            self._write_storage_access_lists(node, incoming)
        return node

    def update(self, instance, validated_data):
        with self._node_transaction():
            incoming = self._take_storage_access_lists(instance, validated_data)
            node = super().update(instance, validated_data)
            self._write_storage_access_lists(node, incoming)
        return node

    def _node_transaction(self):
        # A save sharing its stored rows across nodes (the flow bulk save) writes them all
        # in one transaction that fails whole: a savepoint per node would cost two queries
        # and undo nothing the failure does not.
        return transaction.atomic(savepoint=_STORED_NODE_ROWS_CONTEXT_KEY not in self.context)

    def _take_storage_access_lists(self, instance, validated_data: dict) -> dict:
        if instance is not None and _STORED_NODE_ROWS_CONTEXT_KEY not in self.context:
            _lock_flow_and_reread(instance)
        ceiling = _ceiling_for_request(self.context.get("request"))
        stored_rows = _StoredNodeRows.for_save(
            self.context, self.Meta.model, instance, validated_data
        )
        incoming = _take_node_lists(ceiling, self.Meta.model, instance, validated_data, stored_rows)
        _prepare_node_lists(instance, validated_data, incoming)
        return incoming

    @staticmethod
    def _write_storage_access_lists(node, incoming: dict) -> None:
        _write_node_lists(node, incoming)


def _lock_flow_and_reread(node) -> None:
    """Lock the node's flow row, then re-read the node, before its save is checked.

    Writers of a whole flow (bulk save, version restore, replace import) take the flow
    row by bumping its `save_version`; a single node save takes it here, so it waits for
    them and for any other node save of the flow. The save then checks its stored rows
    and code as the last writer left them, not as an instance read before that writer
    committed. The flow bulk save holds the lock already and skips this (its context
    shares `_StoredNodeRows`). Graph row first, node row second, like the bulk save.
    """
    Graph.all_objects.select_for_update(no_key=True).filter(pk=node.graph_id).exists()
    node.refresh_from_db()
