"""A node's picks of its flow's Flow files on the wire: `[12, 15]`, the storage file of each picked row."""

from agents.serializers.surface_serializers import _is_viewable
from django.db import transaction
from drf_spectacular.utils import extend_schema_field
from rbac.access.entity_permissions.registry import _FILE_KIND_CODE
from rbac.access.entity_permissions.resolver import _PrimaryKeys
from rest_framework import serializers
from tables.models import StorageFile
from tables.serializers.model_serializers.node_serializers.node_file_access_lock_serializers import (
    NodeFileAccessLockSerializerMixin,
)
from tables.serializers.utils.reference_names import (
    ReferenceNamesSerializerMixin,
    _RequestReferences,
)
from tables.services.checked_save_locks import (
    FLOW_LOCKED_CONTEXT_KEY,
    lock_flow,
    lock_flow_for_node_save,
)
from tables.services.machine_file_access.ceiling import _ceiling_for_request
from tables.services.machine_file_access.flow_file_pick_save import (
    FLOW_FILE_PICK_SAVE_CONTEXT_KEY,
    FlowFilePickChange,
    FlowFilePickSave,
)
from tables.services.machine_file_access.flow_files import (
    NODE_FILE_ACCESS_SLOTS,
    NodeFileAccessSlot,
)
from tables.services.machine_file_access.stored_rows import _STORED_NODE_ROWS_CONTEXT_KEY


@extend_schema_field({"type": "array", "items": {"type": "integer", "nullable": True}})
class FlowFilePicksField(serializers.ManyRelatedField):
    """The picks of one slot of a node: the storage file of each row of its flow's Flow files it uses.

    Read in id order; a file the reader cannot view reads as null, and its name is in the
    node's `reference_names`. Written as the whole list of the slot. A null in it is
    ignored: it stands for such a pick, which a save never changes.

    The field of a serializer with `FlowFilePicksSerializerMixin`, which says whether the
    files it names may be picked.
    """

    def __init__(self, slot: NodeFileAccessSlot):
        self._slot = slot
        super().__init__(
            # The child a many relation must have; the files are looked up by the save,
            # never through this queryset.
            child_relation=serializers.PrimaryKeyRelatedField(queryset=StorageFile.objects.none()),
            source=f"{slot.pick_field}.storage_file",
            required=False,
        )

    def get_attribute(self, instance):
        # The node itself: its picks are judged with those of every node rendered next to it.
        return instance

    def to_representation(self, node) -> list[int | None]:
        if node.pk is None:
            return []
        file_ids = sorted(row.storage_file_id for row in getattr(node, self._slot.pick_field).all())
        node_serializer = self.parent
        if not node_serializer._renders_for_a_person():
            return file_ids
        node_serializer._load_references(node)
        references = _RequestReferences.of(self.context["request"])
        return [
            file_id if _is_viewable(references.get(_FILE_KIND_CODE, file_id)) else None
            for file_id in file_ids
        ]

    def to_internal_value(self, data) -> list[int]:
        if not isinstance(data, list):
            self.fail("not_a_list", input_type=type(data).__name__)
        sent = [entry for entry in data if entry is not None]
        primary_keys = _PrimaryKeys(StorageFile)
        file_ids = [primary_keys._read_one(entry) for entry in sent]
        not_ids = [entry for entry, file_id in zip(sent, file_ids, strict=True) if file_id is None]
        if not_ids:
            raise serializers.ValidationError(self.does_not_exist(not_ids))
        return list(dict.fromkeys(file_ids))

    def does_not_exist(self, entries: list) -> list[str]:
        """The refusal of each entry that may not be picked, in DRF's words for an id that names no row.

        The one answer for an entry that is no id, a file that does not exist, another
        organization's, one the saver cannot view and one that is no row of the flow.
        """
        message = self.child_relation.error_messages["does_not_exist"]
        return [message.format(pk_value=entry) for entry in entries]


class FlowFilePicksSerializerMixin(
    NodeFileAccessLockSerializerMixin, ReferenceNamesSerializerMixin
):
    """Gives a node serializer its model's pick fields and saves them with the node.

    The fields are those of `NODE_FILE_ACCESS_SLOTS`, each a `FlowFilePicksField` named
    like the node's field. Every write path of a node saves through its serializer (its
    viewset, the flow bulk save, the classification table service), so the checks of
    `FlowFilePickSave` and the node lock cannot be skipped. A pick field left out of the
    data is unchanged. A serializer that writes the node itself calls
    `_take_flow_file_picks` before and `_write_flow_file_picks` after.
    """

    @property
    def reference_name_fields(self) -> dict[str, str]:
        return {slot.pick_field: _FILE_KIND_CODE for slot in self._slots}

    @property
    def _slots(self) -> tuple[NodeFileAccessSlot, ...]:
        return NODE_FILE_ACCESS_SLOTS[self.Meta.model]

    def get_fields(self):
        fields = super().get_fields()
        for slot in self._slots:
            fields[slot.pick_field] = FlowFilePicksField(slot)
        return fields

    def to_internal_value(self, data):
        attrs = super().to_internal_value(data)
        picks = {
            slot.pick_field: attrs[slot.pick_field]["storage_file"]
            for slot in self._slots
            if slot.pick_field in attrs
        }
        # Each list under its field's own name, without the hop of the field's source.
        attrs.update(picks)
        if any(picks.values()):
            pick_save = self._flow_file_pick_save(self.instance, attrs)
            self._refuse_unpickable(pick_save, picks)
        return attrs

    def create(self, validated_data):
        with self._node_transaction():
            changes = self._take_flow_file_picks(None, validated_data)
            node = super().create(validated_data)
            self._write_flow_file_picks(node, changes)
        return node

    def update(self, instance, validated_data):
        with self._node_transaction():
            changes = self._take_flow_file_picks(instance, validated_data)
            node = super().update(instance, validated_data)
            self._write_flow_file_picks(node, changes)
        return node

    def _node_transaction(self):
        # A save of several nodes (the flow bulk save) writes them all in one transaction
        # that fails whole: a savepoint per node would cost two queries and undo nothing
        # the failure does not.
        return transaction.atomic(savepoint=_STORED_NODE_ROWS_CONTEXT_KEY not in self.context)

    def _take_flow_file_picks(self, instance, validated_data: dict) -> list[FlowFilePickChange]:
        """Take the node's picks out of its data, checked under the flow's save lock.

        Call it inside the save's transaction, before the node is written. The picks
        were validated before the lock was taken, so they are judged again on the rows
        as the last save of the flow left them.

        Args:
            instance: The stored node; None when the save creates it.

        Raises:
            ValidationError: A pick names no row of the flow the saver can view.
            FlowFilePickDeniedError: The saver lacks an action a new pick gives the node.
            MachineFileAccessTooLargeError: A slot's picks do not fit one credential.
        """
        picks = {
            slot: validated_data.pop(slot.pick_field)
            for slot in self._slots
            if slot.pick_field in validated_data
        }
        if instance is not None:
            lock_flow_for_node_save(instance, self.context)
        elif any(picks.values()) and not self.context.get(FLOW_LOCKED_CONTEXT_KEY):
            flow = validated_data["graph"]
            lock_flow(flow.pk, flow.org_id)
        if not picks:
            return []
        pick_save = self._flow_file_pick_save(instance, validated_data)
        self._refuse_unpickable(
            pick_save, {slot.pick_field: file_ids for slot, file_ids in picks.items()}
        )
        return [pick_save.check(instance, slot, file_ids) for slot, file_ids in picks.items()]

    @staticmethod
    def _write_flow_file_picks(node, changes: list[FlowFilePickChange]) -> None:
        for change in changes:
            change.write(node)

    def _flow_file_pick_save(self, instance, data: dict) -> FlowFilePickSave:
        """The pick save the node's save shares through the context, else one for this node alone."""
        shared = self.context.get(FLOW_FILE_PICK_SAVE_CONTEXT_KEY)
        if shared is not None:
            return shared
        # The flow the node is in once saved.
        flow_id = data["graph"].pk if "graph" in data else instance.graph_id
        return FlowFilePickSave(flow_id, _ceiling_for_request(self.context.get("request")))

    def _refuse_unpickable(self, pick_save: FlowFilePickSave, picks: dict[str, list[int]]) -> None:
        errors = {
            field_name: self.fields[field_name].does_not_exist(unpickable)
            for field_name, file_ids in picks.items()
            if (unpickable := pick_save.unpickable(file_ids))
        }
        if errors:
            raise serializers.ValidationError(errors)
