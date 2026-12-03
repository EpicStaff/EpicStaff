"""A node's own file access lists: code nodes, File Extractor and Audio nodes.

Each list is taken out of its node serializer's data, checked under the delegation
ceiling and written here. Reads for a run are the converter's (`converter_service`).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from functools import reduce
from operator import or_

from agents.models.surface_models import StorageAccess
from django.db.models import Model, Q
from tables.models.graph_models import (
    AudioTranscriptionNode,
    ClassificationDecisionTableNode,
    FileExtractorNode,
    PythonNode,
    WebhookTriggerNode,
)
from tables.models.node_storage_access_models import NodeStorageAccessItem, NodeStorageAccessList
from tables.services.machine_file_access.ceiling import MachineFileAccessCeiling
from tables.services.machine_file_access.compiler import FileAccessRow
from tables.services.machine_file_access.rows import (
    _FLAG_NAMES,
    _assert_fits,
    _rows_of,
    _rows_of_data,
)

# What a nested PythonCode changes about the run: its source, its entrypoint, the arguments
# it is called with and the environment it runs in (which is where its libraries come from).
PYTHON_CODE_STEERING_FIELDS: tuple[str, ...] = ("code", "entrypoint", "global_kwargs", "venv")


@dataclass(frozen=True)
class _MachineSlot:
    """One machine of a node: its file access list and the fields that steer its code.

    Attributes:
        list_field: The node's `NodeStorageAccessList` field.
        steering_fields: Plain fields of the node that change what the code does or reads.
        code_fields: Nested PythonCode fields of the node that hold the code.
    """

    list_field: str
    steering_fields: tuple[str, ...] = ()
    code_fields: tuple[str, ...] = ()


# Every node model owning a file access list. Adding one: give the model its list field
# (`_storage_access_list_field`), add its slots here and the serializer mixin of
# `storage_access_list_serializers`, and copy the list in its copy handler.
_MACHINE_SLOTS: dict[type[Model], tuple[_MachineSlot, ...]] = {
    PythonNode: (_MachineSlot("storage_access_list", ("input_map",), ("python_code",)),),
    WebhookTriggerNode: (_MachineSlot("storage_access_list", code_fields=("python_code",)),),
    ClassificationDecisionTableNode: (
        _MachineSlot("pre_storage_access_list", ("pre_input_map",), ("pre_python_code",)),
        _MachineSlot("post_storage_access_list", ("post_input_map",), ("post_python_code",)),
    ),
    FileExtractorNode: (_MachineSlot("storage_access_list"),),
    AudioTranscriptionNode: (_MachineSlot("storage_access_list"),),
}


def _in_node_lists_of(graph: Model) -> Q:
    """Select the `NodeStorageAccessItem` rows of the lists of `graph`'s live nodes."""
    return reduce(
        or_,
        (
            Q(access_list_id__in=model._default_manager.filter(graph=graph).values(slot.list_field))
            for model, slots in _MACHINE_SLOTS.items()
            for slot in slots
        ),
    )


def _file_ids_in_node_lists(graph: Model) -> set[int]:
    """The files the file access lists of `graph`'s live nodes name, in one query."""
    return set(
        NodeStorageAccessItem.objects.filter(_in_node_lists_of(graph)).values_list(
            "storage_file_id", flat=True
        )
    )


def _stored_list_rows(node: Model | None, list_field: str) -> list[FileAccessRow]:
    if node is None:
        return []
    list_id = getattr(node, f"{list_field}_id")
    if list_id is None:
        return []
    return _rows_of(NodeStorageAccessItem.objects.filter(access_list_id=list_id))


def _take_node_lists(
    ceiling: MachineFileAccessCeiling, model: type[Model], node: Model | None, validated_data: dict
) -> dict[str, list[dict]]:
    """Take a node's file access lists out of its serializer's data, after checking the save.

    Per machine of the node: the list being saved must fit one credential; a row added or
    widened needs the saver to hold its actions; changing what the code runs (its
    steering fields or nested code) needs every action the list, as saved, allows. Runs
    before anything is written.

    Args:
        node: The stored node, or None when the save creates it.
        validated_data: The serializer's data; each list field's value is taken out.

    Returns:
        The validated rows of each list the save carries, by list field.

    Raises:
        MachineFileAccessTooLargeError: A saved list does not fit one credential.
        MachineFileAccessDeniedError: The saver lacks an action the save needs.
    """
    slots = _MACHINE_SLOTS[model]
    incoming = {
        slot.list_field: validated_data.pop(slot.list_field)["storage_items"]
        for slot in slots
        if slot.list_field in validated_data
    }
    after_by_slot = {}
    for slot in slots:
        stored = _stored_list_rows(node, slot.list_field)
        items = incoming.get(slot.list_field)
        after = stored if items is None else _rows_of_data(items)
        if items is not None:
            _assert_fits(after)
        after_by_slot[slot] = (stored, after)
    for slot, (stored, after) in after_by_slot.items():
        if node is not None and _steering_changed(node, validated_data, slot):
            ceiling.assert_holds_all(after)
        else:
            ceiling.assert_may_set(before=stored, after=after)
    return incoming


def _prepare_node_lists(node: Model | None, validated_data: dict, incoming: Mapping) -> None:
    """Give the node a list for each one it is saved with and has none of yet, in `validated_data`.

    The node row then points at its list in the same save; rows are written afterwards
    (`_write_node_lists`), so the node's stored content hash is read before they change.
    """
    for list_field, items in incoming.items():
        has_list = node is not None and getattr(node, f"{list_field}_id") is not None
        if items and not has_list:
            validated_data[list_field] = NodeStorageAccessList.objects.create()


def _write_node_lists(node: Model, incoming: Mapping[str, list[dict]]) -> None:
    """Replace the rows of each of the node's lists that the save carries."""
    for list_field, items in incoming.items():
        list_id = getattr(node, f"{list_field}_id")
        if list_id is None:
            continue
        NodeStorageAccessItem.objects.filter(access_list_id=list_id).delete()
        NodeStorageAccessItem.objects.bulk_create(
            NodeStorageAccessItem(
                access_list_id=list_id,
                storage_file=item["storage_file"],
                **{name: item.get(name, StorageAccess.UNSET) for name in _FLAG_NAMES},
            )
            for item in items
        )


def _steering_changed(node: Model, validated_data: dict, slot: _MachineSlot) -> bool:
    for field_name in slot.steering_fields:
        if field_name in validated_data and getattr(node, field_name) != validated_data[field_name]:
            return True
    return any(
        field_name in validated_data
        and _python_code_changed(getattr(node, field_name), validated_data[field_name])
        for field_name in slot.code_fields
    )


def _python_code_changed(current, incoming) -> bool:
    """Whether the nested PythonCode data differs from the stored code in what it runs."""
    if current is None or incoming is None:
        return current is not incoming
    for field_name in PYTHON_CODE_STEERING_FIELDS:
        if field_name not in incoming:
            continue
        if field_name == "venv":
            if getattr(incoming["venv"], "pk", incoming["venv"]) != current.venv_id:
                return True
        elif incoming[field_name] != getattr(current, field_name):
            return True
    return False
