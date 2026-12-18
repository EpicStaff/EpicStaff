"""Every write of a node with file access, or of a row it owns, is judged by the node lock (`NodeFileAccessLock`)."""

import functools
from collections.abc import Iterator
from contextlib import contextmanager

from django.db import transaction
from django.db.models import Model
from rest_framework import serializers
from tables.services.checked_save_locks import lock_flow_for_node_save
from tables.services.machine_file_access.ceiling import _ceiling_for_request
from tables.services.machine_file_access.flow_files import FlowFilesOfRun
from tables.services.machine_file_access.node_lock import (
    NODE_FILE_ACCESS_LOCK_CONTEXT_KEY,
    NodeFileAccessLock,
)

_JUDGED_BY_THE_NODE_LOCK = "_judged_by_the_node_lock"


@contextmanager
def judged_by_the_node_lock(
    node_serializer: serializers.BaseSerializer, node: Model
) -> Iterator[None]:
    """Judge by the node lock everything the block writes of a stored node, its own rows included.

    Runs the block in the save's transaction, under the flow's save lock with the node
    re-read under it (`lock_flow_for_node_save`); enter it before the block checks or
    writes anything. The node is compared as `node_serializer` renders it. A save that
    shares a lock through the serializer context (`NODE_FILE_ACCESS_LOCK_CONTEXT_KEY`)
    compares once it has written everything; otherwise the block's end does.

    Raises:
        NodeLockedError: The node is locked for the person and the block changed it
            beyond its position and connections.
    """
    context = node_serializer.context
    # Inside a bulk save's transaction no savepoint: a refusal fails the whole save.
    with transaction.atomic(savepoint=False):
        lock_flow_for_node_save(node, context)
        shared_lock = context.get(NODE_FILE_ACCESS_LOCK_CONTEXT_KEY)
        node_lock = shared_lock or NodeFileAccessLock(
            _ceiling_for_request(context.get("request")), FlowFilesOfRun(node.graph_id)
        )
        with node_lock.guarding(node_serializer, node):
            yield
        if shared_lock is None:
            node_lock.assert_locked_nodes_unchanged()


class NodeFileAccessLockSerializerMixin:
    """Judges every update of a node with file access by the node lock (`judged_by_the_node_lock`).

    The resolved `update` of every subclass is wrapped, wherever it is defined, so no
    update of such a node escapes the lock. The wrapper runs inside the last-edit tracking
    (`AuthorStampingSerializerMixin`), so a refused save records no edit.

    A save of several nodes (the flow bulk save), or of a node whose children are written
    outside its serializer (the classification table service), shares one lock through
    the context and asks it once everything is written (`assert_locked_nodes_unchanged`).
    """

    def __init_subclass__(cls, **kwargs):
        update = getattr(cls, "update", None)
        if update is not None and not getattr(update, _JUDGED_BY_THE_NODE_LOCK, False):
            cls.update = _judged_by_the_node_lock(update)
        super().__init_subclass__(**kwargs)


def _judged_by_the_node_lock(update):
    @functools.wraps(update)
    def judged_update(self, instance, validated_data):
        with judged_by_the_node_lock(self, instance):
            return update(self, instance, validated_data)

    setattr(judged_update, _JUDGED_BY_THE_NODE_LOCK, True)
    return judged_update
