"""Delete a node's storage access lists when the node itself is deleted.

The node points at its list (node -> list, SET_NULL), so the database never removes
a list whose node goes. Bulk save and version restore delete nodes with
`queryset.delete()`, which skips a model `delete()` override but sends post_delete.
Binning a node sends no post_delete, so a binned node keeps its list for a restore.

Lists are collected per transaction and deleted once on commit, so deleting many
nodes costs one list delete, not one per node.
"""

import threading

from django.db import transaction
from django.db.models import Exists, OuterRef
from django.db.models.signals import post_delete

from tables.models import NodeStorageAccessList

_state = threading.local()


# The node fields are hidden (related_name="+"), so `_meta.related_objects` skips them.
_NODE_RELATIONS = tuple(
    field
    for field in NodeStorageAccessList._meta.get_fields(include_hidden=True)
    if field.one_to_one and field.auto_created and not field.concrete
)


def _list_fields_by_node_model() -> dict[type, list[str]]:
    fields: dict[type, list[str]] = {}
    for relation in _NODE_RELATIONS:
        fields.setdefault(relation.related_model, []).append(relation.field.attname)
    return fields


_LIST_FIELDS_BY_NODE_MODEL = _list_fields_by_node_model()


def _delete_unowned(list_ids: set[int]) -> None:
    # A list still named by a node (binned ones included) is never deleted, even when
    # its id was collected earlier in the same transaction.
    still_owned = [
        Exists(
            relation.related_model._base_manager.filter(**{relation.field.attname: OuterRef("id")})
        )
        for relation in _NODE_RELATIONS
    ]
    lists = NodeStorageAccessList.objects.filter(id__in=list_ids)
    for owned in still_owned:
        lists = lists.exclude(owned)
    lists.delete()


def _flush() -> None:
    pending = getattr(_state, "pending", None)
    if not pending:
        return
    _state.pending = None
    _delete_unowned(pending)


def _collect_storage_access_lists(sender, instance, **kwargs) -> None:
    list_ids = {getattr(instance, name) for name in _LIST_FIELDS_BY_NODE_MODEL[sender]} - {None}
    if not list_ids:
        return
    pending = getattr(_state, "pending", None)
    if pending is None:
        pending = _state.pending = set()
    pending.update(list_ids)
    # Registered on every call, not once per batch: a rollback discards the
    # registration but not `_state`, and re-registering heals that (see python_code_signals).
    transaction.on_commit(_flush)


for node_model in _LIST_FIELDS_BY_NODE_MODEL:
    post_delete.connect(
        _collect_storage_access_lists,
        sender=node_model,
        dispatch_uid=f"delete_storage_access_lists_{node_model._meta.label_lower}",
    )
