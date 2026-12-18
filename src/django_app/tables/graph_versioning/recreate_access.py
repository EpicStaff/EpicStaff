"""Who may bring a version's snapshot back as live nodes in a new flow.

A recycle-bin restore of a version whose flow is in the bin recreates the snapshot's nodes,
as "Create flow from version" does, so it asks what that asks of trigger nodes. The secrets
the snapshot's code declares are checked by `GraphVersioningService.create_graph_from_version`
itself, per secret.
"""

from tables.models import GraphVersion
from tables.services.trigger_nodes import TriggerNodeInspector, trigger_node_access


def assert_user_may_create_flow_from(user, version: GraphVersion) -> None:
    """Refuse a user who may not recreate the trigger nodes `version`'s snapshot holds.

    Trigger nodes need flows:USE in the version's organization.

    Raises:
        FlowWithTriggerNodesRequiresUsePermissionError: The snapshot has a trigger node and
            the user lacks flows:USE.
    """
    # The stored snapshot, before any conversion: trigger node types and the
    # `nodes` layout are the same in every snapshot version.
    if TriggerNodeInspector.has_any_in_flow_entry(version.snapshot or {}):
        trigger_node_access.assert_user_may_recreate(user, version.graph.org_id)
