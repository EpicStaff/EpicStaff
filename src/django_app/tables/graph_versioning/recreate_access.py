"""Who may bring a version's snapshot back as live nodes.

"Create flow from version", rolling a flow back to a version, and a recycle-bin restore of a
version whose flow is in the bin all recreate the snapshot's nodes, so they share these checks.
"""

from tables.models import GraphVersion
from tables.services.secrets.secret_code_inspector import SecretCodeInspector, secret_code_access
from tables.services.trigger_nodes import TriggerNodeInspector, trigger_node_access


def assert_user_may_create_flow_from(user, version: GraphVersion) -> None:
    """Refuse a user who may not recreate what `version`'s snapshot holds.

    Trigger nodes need flows:USE and code declaring a secret needs secrets:USE, in the
    version's organization. The trigger-node check runs first.

    Raises:
        FlowWithTriggerNodesRequiresUsePermissionError: The snapshot has a trigger node and
            the user lacks flows:USE.
        CodeWithSecretsRequiresSecretsUsePermissionError: The snapshot has code declaring a
            secret and the user lacks secrets:USE.
    """
    _check_trigger_nodes_may_be_recreated(user, version)
    _check_secret_code_may_be_recreated(user, version)


def _check_trigger_nodes_may_be_recreated(user, version: GraphVersion) -> None:
    # The stored snapshot, before any conversion: trigger node types and the
    # `nodes` layout are the same in every snapshot version.
    if TriggerNodeInspector.has_any_in_flow_entry(version.snapshot or {}):
        trigger_node_access.assert_user_may_recreate(user, version.graph.org_id)


def _check_secret_code_may_be_recreated(user, version: GraphVersion) -> None:
    # The restored code is the caller's own, and reads the secrets it declares, now or
    # once a purged one is recreated. Snapshot names may not resolve, so no secrets are
    # passed: the restore itself drops and warns about each secret a plugin's service
    # account may not reference (`restore_secret_declarations`).
    if SecretCodeInspector.snapshot_declares_any(version.snapshot or {}):
        secret_code_access.assert_user_may_recreate(user, version.graph.org_id)
