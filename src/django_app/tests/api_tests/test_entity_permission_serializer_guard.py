"""Every serializer field naming an item of a kind by id checks the caller's access to that item.

A plain or org-scoped related field to a flow, agent, tool, knowledge source, secret or
file lets a caller attach an item they cannot see. Such a field must be the access-aware
`EntityPermissionRelatedField`, a secret's `KeptLinkPrimaryKeyRelatedField` (narrowed to
the secrets the caller may view; `SecretUseService` decides Use), a node's
`FlowFilePicksField` (see `_is_access_aware`), or be listed below with the reason it is
no reference.
"""

import pytest
from rest_framework.relations import ManyRelatedField, PrimaryKeyRelatedField
from rest_framework.serializers import BaseSerializer

from rbac.access.entity_permissions.registry import kind_for_model
from rbac.scoping.entity_permission_fields import EntityPermissionRelatedField
from tables.models import Secret
from tables.serializers.model_serializers.node_serializers.flow_file_pick_serializers import (
    FlowFilePicksField,
)
from tables.serializers.utils.soft_delete_fields import KeptLinkPrimaryKeyRelatedField

# A row's own parent: the item it belongs to, checked as that item's child (Edit on the
# parent), never as a reference. (serializer class name, field name).
_NODE_SERIALIZERS_UNDER_A_FLOW = [
    "AgentNode", "AudioTranscriptionNode", "ClassificationDecisionTableNode",
    "DecisionTableNode", "EndNode", "FileExtractorNode", "GraphNote", "KeyValueNode",
    "KnowledgeNode", "PythonNode", "ScheduleTriggerNode", "StartNode", "SubGraphNode",
    "TaskNode", "TelegramTriggerNode", "WebhookTriggerNode", "Edge",
]
PARENT_FIELDS = {
    # The flow a node or edge belongs to, through the node and bulk-save serializers;
    # narrowed to viewable flows by the child viewsets, Edit checked on save.
    *((f"{node}Serializer", "graph") for node in _NODE_SERIALIZERS_UNDER_A_FLOW),
    *((f"{node}BulkSerializer", "graph") for node in _NODE_SERIALIZERS_UNDER_A_FLOW),
    ("KnowledgeNodeReadSerializer", "graph"),
    ("KnowledgeNodeWriteSerializer", "graph"),
    ("TelegramTriggerNodeReadSerializer", "graph"),
    ("WebhookTriggerNodeReadSerializer", "graph"),
    ("GraphNoteSerializer", "graph"),
    # A flow's variables per member belong to the flow.
    ("GraphOrganizationUserSerializer", "graph"),
    # The agent a realtime definition configures, and the tool a tool config belongs to.
    ("RealtimeAgentDefinitionSerializer", "agent_definition"),
    ("PythonCodeToolConfigSerializer", "tool"),
}

# Import and export serializers run without a request: the parent is the row the import
# just created, and a reference to an item it reuses is checked by `EntityReferenceGuard`
# in the import strategy (import, not request, decides what is referenced).
IMPORT_EXPORT_MODULE = "tables.import_export."

# Serializers that cannot be built without arguments, each with the reason none of them
# hides a reference field: DRF's and drf-spectacular's generic bases, and list wrappers
# that need a `child` (their child is walked on its own).
CANNOT_BE_BUILT_BARE = {
    "HyperlinkedModelSerializer": "DRF base, no model",
    "ListSerializer": "DRF list wrapper, needs a child",
    "ModelSerializer": "DRF base, no model",
    "PolymorphicProxySerializer": "drf-spectacular schema helper, needs components",
    "SecretUsageCountListSerializer": "list wrapper, needs a child",
    "SurfaceStorageItemListSerializer": "list wrapper of SurfaceStorageItemWriteSerializer",
    "_StorageAccessRowsSerializer": "list wrapper of a node's file access rows",
}


def _all_serializer_classes():
    from django_app import urls  # noqa: F401  -- importing every route registers every serializer

    seen, stack = set(), [BaseSerializer]
    while stack:
        for subclass in stack.pop().__subclasses__():
            if subclass not in seen:
                seen.add(subclass)
                stack.append(subclass)
    return {cls for cls in seen if not _defined_in_a_test(cls)}


def _defined_in_a_test(serializer_class) -> bool:
    # pytest imports a test file under its bare name ("test_x") as well as under "tests.",
    # so serializers that other test files define for themselves come in either way.
    module = serializer_class.__module__
    return module.startswith("tests.") or module.rpartition(".")[2].startswith("test_")


def _kind_fields_of(serializer):
    """Each writable field naming an item of a kind by id: (name, field, its relation)."""
    for name, field in serializer.get_fields().items():
        relation = field.child_relation if isinstance(field, ManyRelatedField) else field
        if not isinstance(relation, PrimaryKeyRelatedField) or relation.read_only:
            continue
        queryset = getattr(relation, "queryset", None)
        if queryset is not None and kind_for_model(queryset.model) is not None:
            yield name, field, relation


def _is_access_aware(field, relation) -> bool:
    if isinstance(relation, EntityPermissionRelatedField):
        return True
    if isinstance(field, FlowFilePicksField):
        # A node's picks of its flow's Flow files: the child relation looks up nothing
        # (an empty queryset); the node's save refuses a file that is no row of the flow
        # or that the saver cannot view, like a missing one (`FlowFilePickSave.unpickable`).
        return True
    return isinstance(relation, KeptLinkPrimaryKeyRelatedField) and relation.queryset.model is Secret


@pytest.mark.django_db
def test_every_reference_field_to_a_kind_uses_the_access_aware_field():
    unchecked, discovered, not_built = [], set(), []
    for serializer_class in _all_serializer_classes():
        if serializer_class.__module__.startswith(IMPORT_EXPORT_MODULE):
            continue
        try:
            fields = list(_kind_fields_of(serializer_class()))
        except Exception as error:
            if serializer_class.__name__ not in CANNOT_BE_BUILT_BARE:
                not_built.append(f"{serializer_class.__module__}.{serializer_class.__name__}: {error!r}")
            continue
        for name, field, relation in fields:
            key = (serializer_class.__name__, name)
            discovered.add(key)
            if key not in PARENT_FIELDS and not _is_access_aware(field, relation):
                unchecked.append(f"{serializer_class.__module__}.{serializer_class.__name__}.{name}")

    assert not not_built, (
        "These serializers could not be built bare, so their fields were not checked; fix "
        "that, or add them to CANNOT_BE_BUILT_BARE with the reason: " + "; ".join(not_built)
    )
    assert not unchecked, (
        "These fields name an item of a kind by id without checking the caller's access to "
        "it: use EntityPermissionRelatedField, or add the field to PARENT_FIELDS with the "
        "reason it is the row's own parent: " + ", ".join(sorted(unchecked))
    )
    assert not PARENT_FIELDS - discovered, sorted(PARENT_FIELDS - discovered)
