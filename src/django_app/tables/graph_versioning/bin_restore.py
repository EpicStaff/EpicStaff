"""Restoring a flow version from the recycle bin while its flow is still in the bin."""

import uuid

from src.shared.models import UserAction
from user_audit.recorder import record_user_action
from user_audit.targets import fields_to_describe

from tables.graph_versioning.recreate_access import assert_user_may_create_flow_from
from tables.graph_versioning.services import GraphVersioningService
from tables.models import Graph, GraphVersion
from tables.services.approvals.approver_change_access import approver_change_access


def restore_version_into_new_flow(
    version: GraphVersion, user, new_flows: dict[int, Graph]
) -> Graph:
    """Move a binned version whose flow is binned into a live flow made from its snapshot.

    The `restore_without_owner` hook of the flow-version bin resource, so it runs inside
    the restore's transaction: a refused check rolls the whole restore back. The first
    version of a binned flow makes the new flow, named the way "Create flow from version"
    names it, and records its creation; later versions of the same binned flow in the
    request move into that one. The binned flow stays in the bin.

    The version gets a soft-delete batch of its own, so the restore brings back only it,
    not the rest of its old flow's batch.

    Args:
        new_flows: The flows made earlier in this request, keyed by the binned flow's pk.
            A flow made here is added to it.

    Returns:
        The flow the version now belongs to.

    Raises:
        FlowWithTriggerNodesRequiresUsePermissionError: A new flow would recreate trigger
            nodes and the user lacks flows:USE.
        EntityPermissionDeniedError: A new flow would reference a secret, or another item,
            the user lacks the reference action on
            (`GraphVersioningService.create_graph_from_version`).
        ApproversNeedRunPermissionError: A new flow would get Human approval node
            approvers and Run is not in the user's permissions for new flows.
        ApproversNeedMemberViewPermissionError: A new flow would get Human approval node
            approvers and the user lacks memberships:READ.
    """
    new_flow = new_flows.get(version.graph_id)
    if new_flow is None:
        new_flow = _create_flow_from(version, user)
        new_flows[version.graph_id] = new_flow
    GraphVersion.all_objects.filter(pk=version.pk).update(
        graph=new_flow, soft_delete_batch=uuid.uuid4()
    )
    return new_flow


def _create_flow_from(version: GraphVersion, user) -> Graph:
    assert_user_may_create_flow_from(user, version)
    approver_change_access.assert_user_may_create_from_snapshot(
        user, version.snapshot or {}, version.graph.org_id
    )
    result = GraphVersioningService().create_graph_from_version(version, user=user)
    new_flow = Graph.objects.only(*fields_to_describe(Graph)).get(pk=result["graph_id"])
    record_user_action(action=UserAction.CREATED, org_id=version.org_id, target=new_flow)
    return new_flow
