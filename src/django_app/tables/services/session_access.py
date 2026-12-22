from uuid import UUID

from django.db.models import F
from rbac.access.asserts import _assert_row_entity_action
from rbac.access.entity_permissions.registry import kind_for
from rbac.models.enums import Permission
from tables.exceptions import (
    GraphNotFoundError,
    ParentSessionNotFoundError,
    SessionNotFoundError,
)
from tables.models import Graph, Session

_FLOW = kind_for("flow")

# How often an open stream (SSE or the co-editing WebSocket) repeats the access check it
# passed when it opened, so a user who loses access stops receiving within about this long.
ACCESS_RECHECK_INTERVAL_SECONDS = 60


def get_accessible_session(
    user,
    session_id: int,
    action: Permission = Permission.READ,
    *,
    api_key_org_id: int | None,
) -> Session:
    """Fetch a session (its id and status only) by raw id and authorize `user` on its flow.

    For the non-ViewSet session surfaces (run-session SSE stream, get-updates, stop),
    which cannot rely on HasOrgPermission (no DRF `action`) or the X-Organization-Id
    header (SSE). A missing session, a session without a graph or whose graph is in
    the recycle bin, a session in an org the caller is not a member of and a session
    of a flow the caller cannot view all raise the same SessionNotFoundError.
    Superadmin passes unconditionally (PermissionResolver bypass), unless
    `api_key_org_id` (the org of the caller's USER API key) names another org.
    `api_key_org_id` is required so no caller can forget the key's org; pass None
    only for a credential that is not a USER API key.

    Raises:
        SessionNotFoundError (404): no session the caller may know about.
        PermissionDenied (403): a member of the owning org whose role lacks `action`
            on FLOWS, or on the session's flow.
    """
    session = (
        Session.objects.visible()
        .annotate(owner_org_id=F("graph__org_id"))
        .filter(pk=session_id)
        .only("id", "status", "graph_id")
        .first()
    )
    if session is None:
        raise SessionNotFoundError()
    _assert_row_entity_action(
        user,
        _FLOW,
        session.graph_id,
        session.owner_org_id,
        action,
        not_found=SessionNotFoundError(),
        api_key_org_id=api_key_org_id,
    )
    return session


def get_runnable_graph(
    user,
    *,
    graph_id: int | None = None,
    graph_uuid: UUID | None = None,
    api_key_org_id: int | None,
) -> Graph:
    """Fetch the graph to run by id (or uuid when no id is given) and authorize `user`.

    Running a flow requires Run (USE) on that flow, within the graph's own org. A
    missing graph, a graph in an org the caller is not a member of and a flow the
    caller cannot view raise the same GraphNotFoundError. Superadmin passes
    unconditionally, unless `api_key_org_id` (the org of the caller's USER API key,
    None for any other credential) names another org.

    Raises:
        GraphNotFoundError (404): no graph the caller may know about.
        PermissionDenied (403): a member of the owning org whose role lacks USE on FLOWS,
            or on that flow.
    """
    lookup = {"id": graph_id} if graph_id else {"uuid": graph_uuid}
    graph = Graph.objects.filter(**lookup).first()
    if graph is None:
        raise GraphNotFoundError()
    _assert_flow_action(user, graph.id, graph.org_id, Permission.USE, api_key_org_id=api_key_org_id)
    return graph


def assert_graph_readable(user, graph_id: int, *, api_key_org_id: int | None) -> None:
    """Authorize `user` to read the graph `graph_id`, taking the org from the graph row.

    For surfaces that carry no active org (the graph co-editing websocket). A missing
    graph, a graph in the recycle bin, a graph in an org the caller is not a member of
    and a flow the caller cannot view raise the same GraphNotFoundError. Superadmin
    passes unconditionally, unless `api_key_org_id` (the org of the caller's USER API
    key) names another org.

    Raises:
        GraphNotFoundError (404): no graph the caller may know about, including a flow
            the caller cannot view: View is the action asked, so there is no 403.
    """
    owner_org_id = Graph.objects.filter(pk=graph_id).values_list("org_id", flat=True).first()
    if owner_org_id is None:
        raise GraphNotFoundError()
    _assert_flow_action(
        user, graph_id, owner_org_id, Permission.READ, api_key_org_id=api_key_org_id
    )


def _assert_flow_action(
    user, graph_id: int, owner_org_id: int, action: Permission, *, api_key_org_id: int | None
) -> None:
    _assert_row_entity_action(
        user,
        _FLOW,
        graph_id,
        owner_org_id,
        action,
        not_found=GraphNotFoundError(),
        api_key_org_id=api_key_org_id,
    )


def assert_parent_session_in_org(parent_session_id: int, org_id: int) -> None:
    """Reject a parent session that does not belong to the organization `org_id`.

    A sub-session is deleted together with its parent (`Session.parent_session`
    cascades), so a parent in another organization would let that organization
    delete this one. A missing parent and another organization's parent raise
    the same error, so the response never reveals that a session id exists. A
    parent whose flow is in the recycle bin is missing too.

    Raises:
        ParentSessionNotFoundError (400): no session with this id in the organization.
    """
    if not Session.objects.visible_in_org(org_id).filter(id=parent_session_id).exists():
        raise ParentSessionNotFoundError()
