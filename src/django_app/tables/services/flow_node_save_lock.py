"""The lock every save of a flow's nodes takes before it is checked: the flow's Graph row.

A save is checked (file access ceiling, secret Use) against the node as stored. Two saves
of one node in flight at once must not both be checked against what the first one is
about to change, so each save locks the flow, then re-reads what it checks. Writers of a
whole flow (bulk save, version restore, replace import) take the same row; every writer
takes it before any node row, so none of them can deadlock another.
"""

from django.db.models import Model
from tables.models.graph_models import Graph

# Set in a serializer context once the flow is locked and the node(s) the save checks were
# read under the lock; the node serializers then skip locking again.
FLOW_LOCKED_CONTEXT_KEY = "flow_locked_for_node_save"


def lock_flow(graph_id: int | None) -> None:
    """Lock the flow's row until the transaction ends; must run inside one.

    FOR NO KEY UPDATE: the lock a bulk save's `save_version` bump takes, so the two wait
    for each other, while inserts referencing the flow (a KEY SHARE lock) do not wait.
    """
    Graph.all_objects.select_for_update(no_key=True).filter(pk=graph_id).exists()


def lock_flow_for_node_save(node: Model, context: dict) -> None:
    """Lock the node's flow and re-read the node, unless `context` says this was done.

    Call it inside the save's transaction, before any check of the save. Marks `context`,
    so a later call for the same save (the view's, then the serializer's) costs nothing.
    """
    if context.get(FLOW_LOCKED_CONTEXT_KEY):
        return
    lock_flow(node.graph_id)
    node.refresh_from_db()
    context[FLOW_LOCKED_CONTEXT_KEY] = True
