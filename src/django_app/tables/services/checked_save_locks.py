"""The locks a permission-checked save takes before it is checked.

A save that runs a machine file ceiling check or a secret Use check on code judges rows
other saves may be changing: its own stored rows, and the rows of the surfaces, tools,
flows and agents it reaches. So it first takes its organization's checked-save lock
(`lock_org_checked_saves`), which every such save of the organization takes, then the
row lock of what it writes, then re-reads what it checks. Taking the organization lock
before any row lock keeps one order everywhere, so no two of these saves deadlock.
"""

from django.db import connection
from django.db.models import Model
from tables.models.graph_models import Graph

# The first key of the two-key `pg_advisory_xact_lock`. Negative, so it never meets a lock
# keyed by an organization id first (`copy_services.helpers.name_lock_key`).
_CHECKED_SAVES_LOCK_NAMESPACE = -0x53415645

# Set in a serializer context once the flow is locked and the node(s) the save checks were
# read under the lock; the node serializers then skip locking again.
FLOW_LOCKED_CONTEXT_KEY = "flow_locked_for_node_save"


def lock_org_checked_saves(org_id: int | None) -> None:
    """Take the organization's checked-save lock until the transaction ends.

    Every save of the organization that runs a machine file ceiling check or a secret Use
    check on code takes it first, before any row lock. A row with no organization (a
    built-in tool, which only its labels change on) takes none.

    Raises:
        RuntimeError: Called outside a transaction, where the lock would be released
            at once.
    """
    if org_id is None:
        return
    if not connection.in_atomic_block:
        raise RuntimeError("lock_org_checked_saves() must run inside transaction.atomic().")
    # ponytail: one lock per organization, so every permission-checked save of an
    # organization waits for the one before it; keys per machine if throughput matters.
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(%s, %s)", [_CHECKED_SAVES_LOCK_NAMESPACE, org_id]
        )


def lock_flow(graph_id: int | None, org_id: int | None) -> None:
    """Take the organization's checked-save lock, then the flow's row, until the transaction ends.

    The row lock is FOR NO KEY UPDATE: the lock a bulk save's `save_version` bump takes,
    so the two wait for each other, while inserts referencing the flow (a KEY SHARE lock)
    do not wait.
    """
    lock_org_checked_saves(org_id)
    Graph.all_objects.select_for_update(no_key=True).filter(pk=graph_id).exists()


def lock_flow_for_node_save(node: Model, context: dict) -> None:
    """Lock the node's organization and flow and re-read the node, unless `context` says this was done.

    Call it inside the save's transaction, before any check of the save. Marks `context`,
    so a later call for the same save (the view's, then the serializer's) costs nothing.
    """
    if context.get(FLOW_LOCKED_CONTEXT_KEY):
        return
    org_id = Graph.all_objects.filter(pk=node.graph_id).values_list("org_id", flat=True).first()
    lock_flow(node.graph_id, org_id)
    node.refresh_from_db()
    context[FLOW_LOCKED_CONTEXT_KEY] = True
