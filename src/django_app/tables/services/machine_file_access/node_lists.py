"""A node's own file access lists: code nodes, File Extractor and Audio nodes.

Reads for a run are the converter's (`converter_service`).
"""

from dataclasses import dataclass
from functools import reduce
from operator import or_

from django.db.models import Model, Q
from tables.models.graph_models import (
    AudioTranscriptionNode,
    ClassificationDecisionTableNode,
    FileExtractorNode,
    PythonNode,
    WebhookTriggerNode,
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
# (`_storage_access_list_field`), add its slots here, and copy the list in its copy handler.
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
