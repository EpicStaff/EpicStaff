"""A Human approval node copied with its flow, or brought back by a version restore,
a new flow from a version or a recycle-bin restore.

A copied flow's node routes to the copy's own nodes. Approvers decide how the flow runs,
so bringing back a flow with approvers needs Run and MEMBERSHIPS:READ: Run in the role's
permissions for new flows for a copy, a new flow from a version or a version bin restore
as a new flow (the flow is created),
Run on the flow itself for a recycle-bin restore or a version restore that brings back other
approvers than the live flow has.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from rbac.models.enums import Permission, ResourceType
from tables.graph_versioning.services import GraphVersioningService
from tables.models import Graph, GraphVersion, HumanApprovalNode
from tables.services.copy_services.graph_copy_service import GraphCopyService
from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.entity_permission_fixtures import give_rule, make_role
from tests.human_approval_helpers import (
    OPTIONS,
    TEXT_FORM,
    add_human_node,
    add_member,
    choices_form,
    flow_with_start,
    human_node_payload,
    org_client,
    python_node,
    save_flow,
    stored_human_nodes,
)
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


@pytest.mark.django_db
def test_copy_points_the_routes_at_the_copied_nodes(acme, admin_acme, member_only):
    editor = org_client(admin_acme, acme)
    source, _ = flow_with_start(acme, "Refunds")
    pay_out = python_node(source, "Pay out", 1)
    tell_customer = python_node(source, "Tell the customer", 2)
    add_human_node(
        editor,
        source,
        approver_user_ids=[member_only.id],
        approved_next_node_id=pay_out.id,
        rejected_next_node_id=tell_customer.id,
    )

    copy = GraphCopyService().copy(source, org_id=acme.id).instance

    copied_nodes = {
        node["node_name"]: node["id"]
        for node in editor.get(f"/api/graphs/{copy.id}/").data["python_node_list"]
    }
    (copied_human_node,) = stored_human_nodes(editor, copy)
    assert copied_human_node["approved_next_node_id"] == copied_nodes["Pay out"]
    assert copied_human_node["rejected_next_node_id"] == copied_nodes["Tell the customer"]
    assert {copied_nodes["Pay out"], copied_nodes["Tell the customer"]}.isdisjoint(
        {pay_out.id, tell_customer.id}
    )
    assert copied_human_node["approver_user_ids"] == [member_only.id]


FORM_FIELDS = (
    "response_type",
    "choices",
    "allow_multiple_choices",
    "allow_other_answer",
    "answered_next_node_id",
)


def _form_of(node: dict) -> dict:
    return {field: node.get(field) for field in FORM_FIELDS}


def _python_node_id(editor, flow: Graph, name: str) -> int:
    return next(
        node["id"]
        for node in editor.get(f"/api/graphs/{flow.id}/").data["python_node_list"]
        if node["node_name"] == name
    )


@pytest.fixture
def choices_flow(acme, admin_acme, member_only) -> Graph:
    """A flow whose Choices node allows several answers and "Other", and routes Answered to
    "Pay out"."""
    flow, _ = flow_with_start(acme, "Refunds")
    pay_out = python_node(flow, "Pay out", 1)
    add_human_node(
        org_client(admin_acme, acme),
        flow,
        approver_user_ids=[member_only.id],
        **choices_form(allow_multiple=True, allow_other=True),
        answered_next_node_id=pay_out.id,
    )
    return flow


@pytest.mark.django_db
def test_copy_keeps_the_choices_form_and_points_answered_at_the_copied_node(
    acme, admin_acme, choices_flow
):
    editor = org_client(admin_acme, acme)

    copy = GraphCopyService().copy(choices_flow, org_id=acme.id).instance

    (copied_node,) = stored_human_nodes(editor, copy)
    copied_pay_out = _python_node_id(editor, copy, "Pay out")
    assert _form_of(copied_node) == {
        "response_type": "choices",
        "choices": OPTIONS,
        "allow_multiple_choices": True,
        "allow_other_answer": True,
        "answered_next_node_id": copied_pay_out,
    }
    assert copied_pay_out != _python_node_id(editor, choices_flow, "Pay out")


@pytest.mark.django_db
def test_restoring_a_version_brings_back_the_choices_form(acme, admin_acme, choices_flow):
    editor = org_client(admin_acme, acme)
    version = GraphVersioningService().save_version(graph=choices_flow, name="v1")
    (node,) = stored_human_nodes(editor, choices_flow)
    response = save_flow(
        editor,
        choices_flow,
        human_approval_node_list=[
            human_node_payload(
                choices_flow,
                id=node["id"],
                node_name=node["node_name"],
                approver_user_ids=node["approver_user_ids"],
                **TEXT_FORM,
            )
        ],
    )
    assert response.status_code == status.HTTP_200_OK, response.content
    assert stored_human_nodes(editor, choices_flow)[0].get("response_type") == "text"

    response = _restore(editor, version)

    assert response.status_code == status.HTTP_200_OK, response.content
    (restored,) = stored_human_nodes(editor, choices_flow)
    assert _form_of(restored) == {
        "response_type": "choices",
        "choices": OPTIONS,
        "allow_multiple_choices": True,
        "allow_other_answer": True,
        "answered_next_node_id": _python_node_id(editor, choices_flow, "Pay out"),
    }


# --- Version restore: bringing other approvers back needs FLOWS:USE and MEMBERSHIPS:READ --

APPROVERS_DENIED_CODE = "approvers_need_run_permission"
APPROVERS_NEED_MEMBER_VIEW_CODE = "approvers_need_member_view_permission"
NO_USE_WITH_MEMBER_VIEW = {
    ResourceType.FLOWS: Permission.CREATE | Permission.READ | Permission.UPDATE,
    ResourceType.MEMBERSHIPS: Permission.READ,
}
FLOWS_EDITOR = Permission.CREATE | Permission.READ | Permission.UPDATE


@pytest.fixture
def versioned_flow(acme, admin_acme, member_only) -> tuple[Graph, GraphVersion]:
    """A flow whose version lists `member_only` as the approver, saved before the test edits it."""
    source, _ = flow_with_start(acme, "Refunds")
    add_human_node(org_client(admin_acme, acme), source, approver_user_ids=[member_only.id])
    return source, GraphVersioningService().save_version(graph=source, name="v1")


def _change_live_approvers(editor, flow: Graph, approver_ids: list[int]) -> None:
    (node,) = stored_human_nodes(editor, flow)
    response = save_flow(
        editor,
        flow,
        human_approval_node_list=[
            human_node_payload(
                flow, id=node["id"], node_name=node["node_name"], approver_user_ids=approver_ids
            )
        ],
    )
    assert response.status_code == 200, response.content


def _restore(client, version: GraphVersion):
    version.graph.refresh_from_db()
    return client.post(
        reverse("graph-versions-restore", args=[version.id]),
        {"save_version": version.graph.save_version},
        format="json",
    )


def _live_approver_ids(editor, flow: Graph) -> list[int]:
    (node,) = stored_human_nodes(editor, flow)
    return sorted(node["approver_user_ids"])


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("grants", "denied_code"),
    [
        pytest.param(NO_USE_WITH_MEMBER_VIEW, APPROVERS_DENIED_CODE, id="without-flows-use"),
        pytest.param(
            {ResourceType.FLOWS: FLOWS_EDITOR | Permission.USE},
            APPROVERS_NEED_MEMBER_VIEW_CODE,
            id="without-member-view",
        ),
    ],
)
def test_restoring_other_approvers_without_flows_use_or_member_view_is_refused(
    acme, admin_acme, versioned_flow, custom_role_member, grants, denied_code
):
    editor = org_client(admin_acme, acme)
    flow, version = versioned_flow
    _change_live_approvers(editor, flow, [admin_acme.id])
    flow.refresh_from_db()
    save_version_before = flow.save_version
    versions_before = GraphVersion.objects.filter(graph=flow).count()
    restorer_without_access = custom_role_member(acme, grants, "approver-restorer-no-access")

    response = _restore(org_client(restorer_without_access, acme), version)

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert response.data["errors"][0]["code"] == denied_code
    flow.refresh_from_db()
    assert flow.save_version == save_version_before
    assert GraphVersion.objects.filter(graph=flow).count() == versions_before
    assert _live_approver_ids(editor, flow) == [admin_acme.id]


@pytest.mark.django_db
def test_restoring_the_same_approvers_needs_no_flows_use(
    acme, admin_acme, member_only, versioned_flow, custom_role_member
):
    editor = org_client(admin_acme, acme)
    flow, version = versioned_flow
    restorer_without_use = custom_role_member(
        acme, {ResourceType.FLOWS: FLOWS_EDITOR}, "same-approvers-restorer-no-use"
    )

    response = _restore(org_client(restorer_without_use, acme), version)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _live_approver_ids(editor, flow) == [member_only.id]


@pytest.mark.django_db
def test_restoring_other_approvers_with_flows_update_use_and_member_view_brings_them_back(
    acme, admin_acme, member_only, versioned_flow, custom_role_member
):
    editor = org_client(admin_acme, acme)
    flow, version = versioned_flow
    _change_live_approvers(editor, flow, [admin_acme.id])
    restorer_with_use = custom_role_member(
        acme,
        {
            ResourceType.FLOWS: FLOWS_EDITOR | Permission.USE,
            ResourceType.MEMBERSHIPS: Permission.READ,
        },
        "approver-restorer-use",
    )

    response = _restore(org_client(restorer_with_use, acme), version)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _live_approver_ids(editor, flow) == [member_only.id]


# --- Copy, new flow from a version, recycle-bin restore: a flow with approvers needs FLOWS:USE
# and MEMBERSHIPS:READ


@pytest.fixture
def flow_with_approvers(acme, admin_acme, member_only) -> Graph:
    """A flow whose Human approval node lists `member_only`."""
    flow, _ = flow_with_start(acme, "Refunds")
    add_human_node(org_client(admin_acme, acme), flow, approver_user_ids=[member_only.id])
    return flow


def _row_counts() -> dict:
    return {
        "graphs": Graph.all_objects.count(),
        "active_graphs": Graph.all_objects.filter(active=True).count(),
        "graph_versions": GraphVersion.objects.count(),
        "human_approval_nodes": HumanApprovalNode.all_objects.count(),
        "active_human_approval_nodes": HumanApprovalNode.all_objects.filter(active=True).count(),
    }


def _new_flow_id(response) -> int:
    """The id of the flow a copy, create-graph or version bin restore answer made."""
    if "created_flow" in response.data:
        return response.data["created_flow"]["id"]
    return response.data.get("graph_id") or response.data["id"]


def _copy(flow: Graph):
    return lambda client: client.post(reverse("graphs-copy", args=[flow.id]), {}, format="json")


def _create_graph_from_version(flow: Graph):
    version = GraphVersioningService().save_version(graph=flow, name="v1")
    return lambda client: client.post(
        reverse("graph-versions-create-graph", args=[version.id]), format="json"
    )


def _restore_from_the_bin(flow: Graph):
    flow.delete()
    return lambda client: client.post(f"/api/graphs/{flow.id}/restore/", format="json")


def _restore_a_version_of_a_binned_flow(flow: Graph):
    """Restoring a version whose flow stays in the bin makes a new flow from the snapshot.

    The version is binned on its own first, so its batch holds no Human approval node: only
    the snapshot carries the approvers.
    """
    version = GraphVersioningService().save_version(graph=flow, name="v1")
    version.delete()
    flow.delete()
    return lambda client: client.post(f"/api/flow-versions-bin/{version.id}/restore/")


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("grants", "denied_code"),
    [
        pytest.param(NO_USE_WITH_MEMBER_VIEW, APPROVERS_DENIED_CODE, id="without-flows-use"),
        pytest.param(
            {ResourceType.FLOWS: FLOWS_EDITOR | Permission.USE},
            APPROVERS_NEED_MEMBER_VIEW_CODE,
            id="without-member-view",
        ),
    ],
)
@pytest.mark.parametrize(
    "prepare",
    [
        pytest.param(_copy, id="copy"),
        pytest.param(_create_graph_from_version, id="create-graph-from-version"),
        pytest.param(_restore_from_the_bin, id="recycle-bin-restore"),
        pytest.param(_restore_a_version_of_a_binned_flow, id="version-bin-restore-new-flow"),
    ],
)
def test_bringing_back_a_flow_with_approvers_without_flows_use_or_member_view_is_refused(
    acme, flow_with_approvers, custom_role_member, prepare, grants, denied_code
):
    send = prepare(flow_with_approvers)
    caller_without_access = custom_role_member(acme, grants, "approver-copier-without-access")
    before = _row_counts()

    response = send(org_client(caller_without_access, acme))

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert response.data["errors"][0]["code"] == denied_code
    assert _row_counts() == before


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("prepare", "success", "made_a_new_flow"),
    [
        pytest.param(_copy, status.HTTP_201_CREATED, True, id="copy"),
        pytest.param(
            _create_graph_from_version,
            status.HTTP_201_CREATED,
            True,
            id="create-graph-from-version",
        ),
        pytest.param(_restore_from_the_bin, status.HTTP_200_OK, False, id="recycle-bin-restore"),
        pytest.param(
            _restore_a_version_of_a_binned_flow,
            status.HTTP_200_OK,
            True,
            id="version-bin-restore-new-flow",
        ),
    ],
)
def test_bringing_back_a_flow_with_approvers_with_flows_use_keeps_the_approvers(
    acme,
    admin_acme,
    member_only,
    flow_with_approvers,
    custom_role_member,
    prepare,
    success,
    made_a_new_flow,
):
    send = prepare(flow_with_approvers)
    caller_with_use = custom_role_member(
        acme,
        {
            ResourceType.FLOWS: FLOWS_EDITOR | Permission.USE,
            ResourceType.MEMBERSHIPS: Permission.READ,
        },
        "approver-copier-use",
    )

    response = send(org_client(caller_with_use, acme))

    assert response.status_code == success, response.content
    result_id = _new_flow_id(response) if made_a_new_flow else flow_with_approvers.id
    if made_a_new_flow:
        assert result_id != flow_with_approvers.id
    result = Graph.objects.get(pk=result_id)
    assert _live_approver_ids(org_client(admin_acme, acme), result) == [member_only.id]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("flows_for_new_items", "success"),
    [
        # Run on the source flow comes only from the role's rule on it: the copy, a new
        # flow, would hold approvers its maker may not run.
        pytest.param(FLOWS_EDITOR, False, id="run-only-on-the-source-flow"),
        pytest.param(FLOWS_EDITOR | Permission.USE, True, id="run-for-new-flows"),
    ],
)
def test_copying_a_flow_with_approvers_needs_run_in_the_permissions_for_new_flows(
    acme, admin_acme, member_only, flow_with_approvers, django_user_model, flows_for_new_items, success
):
    role = make_role(
        acme,
        "Refunds runner",
        **{
            ResourceType.FLOWS.value: int(flows_for_new_items),
            ResourceType.MEMBERSHIPS.value: int(Permission.READ),
        },
    )
    give_rule(role, flow_with_approvers, Permission.READ | Permission.UPDATE | Permission.USE)
    copier = add_member(django_user_model, acme, role, "refunds.runner@acme.example", "Pat Runner")
    before = _row_counts()

    response = _copy(flow_with_approvers)(org_client(copier, acme))

    if not success:
        assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
        assert response.data["errors"][0]["code"] == APPROVERS_DENIED_CODE
        assert _row_counts() == before
        return
    assert response.status_code == status.HTTP_201_CREATED, response.content
    copy = Graph.objects.get(pk=_new_flow_id(response))
    assert _live_approver_ids(org_client(admin_acme, acme), copy) == [member_only.id]
