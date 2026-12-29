"""A Human approval node saves with its member approvers and its Approved / Rejected routes,
comes back the same from the graph GET, and refuses settings it cannot run with.

Approvers decide how the flow runs, so a save that adds or removes approvers also needs
Run on the flow and MEMBERSHIPS:READ; a save that leaves the approver lists alone needs only
FLOWS:UPDATE. Approver names and emails are shown only to a reader with MEMBERSHIPS:READ.
"""

import json

import pytest
from rest_framework import status

from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.models import Graph
from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.entity_permission_fixtures import give_rule, make_role
from tests.human_approval_helpers import (
    MESSAGE,
    OPTIONS,
    TEXT_FORM,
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

NEW_NODE_TEMP_ID = "aaaa0001-0001-0001-0001-aaaaaaaaaaaa"
APPROVERS_DENIED_CODE = "approvers_need_run_permission"
APPROVERS_NEED_MEMBER_VIEW_CODE = "approvers_need_member_view_permission"
FLOWS_EDITOR = Permission.CREATE | Permission.READ | Permission.UPDATE | Permission.DELETE


def _python_node_payload(graph: Graph, temp_id: str, name: str) -> dict:
    return {
        "graph": graph.id,
        "temp_id": temp_id,
        "node_name": name,
        "python_code": {"code": "def main(): return 1", "entrypoint": "main", "libraries": []},
    }


@pytest.fixture
def flow(acme):
    graph, _start = flow_with_start(acme, "Refunds")
    return graph


@pytest.fixture
def editor(admin_acme, acme):
    return org_client(admin_acme, acme)


@pytest.mark.django_db
def test_node_with_member_approvers_and_routes_comes_back_from_the_graph(
    editor, flow, admin_acme, member_only
):
    approve_target = python_node(flow, "Pay out", 1)

    response = save_flow(
        editor,
        flow,
        python_node_list=[_python_node_payload(flow, NEW_NODE_TEMP_ID, "Tell the customer")],
        human_approval_node_list=[
            human_node_payload(
                flow,
                input_map={"amount": "variables.amount"},
                approver_user_ids=[admin_acme.id, member_only.id],
                # External email approvers are gone: a client that still sends them stores nothing.
                approver_emails=["auditor@outside.example"],
                approved_next_node_id=approve_target.id,
                rejected_next_node_temp_id=NEW_NODE_TEMP_ID,
            )
        ],
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    reject_target_id = next(
        node["id"] for node in response.data["python_node_list"]
        if node["node_name"] == "Tell the customer"
    )
    (node,) = stored_human_nodes(editor, flow)
    assert node["node_name"] == "Refund approval"
    assert node["message"] == MESSAGE
    assert node["input_map"] == {"amount": "variables.amount"}
    assert node["output_variable_path"] == "variables.approval"
    assert sorted(node["approver_user_ids"]) == sorted([admin_acme.id, member_only.id])
    assert node["approved_next_node_id"] == approve_target.id
    assert node["rejected_next_node_id"] == reject_target_id
    assert "approver_emails" not in node
    assert "auditor@outside.example" not in json.dumps(node)


def _members(django_user_model, org, role, count: int) -> list:
    return [
        add_member(django_user_model, org, role, f"approver-{index}@acme.example", f"Approver {index}")
        for index in range(count)
    ]


def _twenty_one_ids_and_a_duplicate(case) -> list[int]:
    ids = [member.id for member in case["make_members"](21)]
    return [*ids, ids[0]]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("make_fields", "field", "code"),
    [
        pytest.param(
            # A duplicate is dropped before the count, so it does not hide the 21 distinct ones.
            lambda case: {"approver_user_ids": _twenty_one_ids_and_a_duplicate(case)},
            "approver_user_ids",
            "too_many",
            id="21-approvers-after-de-duplication",
        ),
        pytest.param(
            lambda case: {"approver_user_ids": [case["outsider"].id]},
            "approver_user_ids",
            "not_member",
            id="user-of-another-org",
        ),
        pytest.param(
            lambda case: {
                "approver_user_ids": [case["member"].id],
                "approved_next_node_id": case["other_graph_node"].id,
            },
            "approved_next_node_id",
            "other_graph",
            id="approved-route-to-another-graph",
        ),
        pytest.param(
            lambda case: {
                "approver_user_ids": [case["member"].id],
                "rejected_next_node_id": case["other_graph_node"].id,
            },
            "rejected_next_node_id",
            "other_graph",
            id="rejected-route-to-another-graph",
        ),
        *[
            pytest.param(
                lambda case, options=options: {
                    "approver_user_ids": [case["member"].id],
                    **choices_form(options=options),
                },
                "choices",
                code,
                id=case_id,
            )
            for options, code, case_id in [
                (["Yes"], "required", "one-option"),
                ([f"Option {number}" for number in range(21)], "too_many", "21-options"),
                (["Yes", ""], "invalid", "empty-option"),
                (["Yes", "   "], "invalid", "option-of-only-spaces"),
                (["Yes", "x" * 201], "invalid", "201-character-option"),
                (["Yes", 5], "invalid", "option-sent-as-a-number"),
                (["Yes", "yes"], "duplicate", "options-equal-ignoring-case"),
                (["Yes", "Yes "], "duplicate", "options-equal-after-stripping"),
            ]
        ],
    ],
)
def test_invalid_node_settings_refuse_the_save_and_write_nothing(
    editor,
    flow,
    acme,
    beta,
    member_only,
    role_member,
    django_user_model,
    make_fields,
    field,
    code,
):
    other_graph, _ = flow_with_start(acme, "Other flow")
    case = {
        "member": member_only,
        "make_members": lambda count: _members(django_user_model, acme, role_member, count),
        "outsider": add_member(
            django_user_model, beta, role_member, "outsider@beta.example", "Outsider"
        ),
        "other_graph_node": python_node(other_graph, "Elsewhere", 1),
    }
    flow.refresh_from_db()
    save_version_before = flow.save_version

    response = save_flow(
        editor, flow, human_approval_node_list=[human_node_payload(flow, **make_fields(case))]
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert [(item["attr"], item["code"]) for item in response.data["errors"]] == [
        (f"human_approval_node_list.0.{field}", code)
    ]
    flow.refresh_from_db()
    assert flow.save_version == save_version_before
    assert stored_human_nodes(editor, flow) == []


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("message", "with_approver"),
    [
        # Only a run needs an active approver; an unfinished node can be saved.
        pytest.param("", True, id="empty-message"),
        pytest.param(MESSAGE, False, id="no-approvers"),
        pytest.param("", False, id="empty-message-and-no-approvers"),
    ],
)
def test_a_node_without_a_message_or_approvers_is_saved(
    editor, flow, member_only, message, with_approver
):
    approver_user_ids = [member_only.id] if with_approver else []

    response = save_flow(
        editor,
        flow,
        human_approval_node_list=[
            human_node_payload(flow, message=message, approver_user_ids=approver_user_ids)
        ],
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    (node,) = stored_human_nodes(editor, flow)
    assert node["message"] == message
    assert node["approver_user_ids"] == approver_user_ids


FORM_FIELDS = (
    "response_type",
    "choices",
    "allow_multiple_choices",
    "allow_other_answer",
    "approved_next_node_id",
    "rejected_next_node_id",
    "answered_next_node_id",
)


def _form_and_routes(node: dict) -> dict:
    return {field: node.get(field) for field in FORM_FIELDS}


@pytest.mark.django_db
def test_each_form_comes_back_from_the_graph_with_only_its_own_routes(editor, flow, member_only):
    pay_out = python_node(flow, "Pay out", 1)
    ask_again = python_node(flow, "Ask again", 2)

    response = save_flow(
        editor,
        flow,
        python_node_list=[_python_node_payload(flow, NEW_NODE_TEMP_ID, "Log the answer")],
        human_approval_node_list=[
            human_node_payload(
                flow,
                node_name="Pick a refund",
                approver_user_ids=[member_only.id],
                **choices_form(allow_multiple=True, allow_other=True),
                answered_next_node_id=pay_out.id,
                # Approved is no route of a Choices form.
                approved_next_node_id=ask_again.id,
            ),
            human_node_payload(
                flow,
                node_name="Explain the refund",
                approver_user_ids=[member_only.id],
                **TEXT_FORM,
                # "Other" belongs to a Choices form.
                allow_other_answer=True,
                answered_next_node_temp_id=NEW_NODE_TEMP_ID,
                # Approved is no route of a Text form, also when it points at a new node.
                approved_next_node_temp_id=NEW_NODE_TEMP_ID,
            ),
            human_node_payload(
                flow,
                node_name="Approve the refund",
                approver_user_ids=[member_only.id],
                response_type="boolean",
                # Options and Answered belong to the other forms.
                choices=["Yes", "No"],
                allow_other_answer=True,
                approved_next_node_id=pay_out.id,
                answered_next_node_id=ask_again.id,
            ),
        ],
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    log_id = next(
        node["id"] for node in response.data["python_node_list"]
        if node["node_name"] == "Log the answer"
    )
    nodes = {node["node_name"]: node for node in stored_human_nodes(editor, flow)}
    assert _form_and_routes(nodes["Pick a refund"]) == {
        "response_type": "choices",
        "choices": OPTIONS,
        "allow_multiple_choices": True,
        "allow_other_answer": True,
        "approved_next_node_id": None,
        "rejected_next_node_id": None,
        "answered_next_node_id": pay_out.id,
    }
    assert _form_and_routes(nodes["Explain the refund"]) == {
        "response_type": "text",
        "choices": [],
        "allow_multiple_choices": False,
        "allow_other_answer": False,
        "approved_next_node_id": None,
        "rejected_next_node_id": None,
        "answered_next_node_id": log_id,
    }
    assert _form_and_routes(nodes["Approve the refund"]) == {
        "response_type": "boolean",
        "choices": [],
        "allow_multiple_choices": False,
        "allow_other_answer": False,
        "approved_next_node_id": pay_out.id,
        "rejected_next_node_id": None,
        "answered_next_node_id": None,
    }


@pytest.mark.django_db
def test_options_are_stored_without_surrounding_spaces(editor, flow, member_only):
    response = save_flow(
        editor,
        flow,
        human_approval_node_list=[
            human_node_payload(
                flow,
                approver_user_ids=[member_only.id],
                **choices_form(options=[" Refund ", "Store credit  "]),
            )
        ],
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    (node,) = stored_human_nodes(editor, flow)
    assert node["choices"] == ["Refund", "Store credit"]


# --- Timeout --------------------------------------------------------------------------------

TIMEOUT_FIELDS = ("timeout_enabled", "timeout_seconds", "timeout_next_node_id")


def _timeout_settings(node: dict) -> dict:
    return {field: node.get(field) for field in TIMEOUT_FIELDS}


@pytest.mark.parametrize(
    ("sent_enabled", "sent_seconds", "expected_seconds", "expected_route_kept"),
    [
        pytest.param(True, 3600, 3600, True, id="enabled-keeps-the-wait-and-the-timeout-route"),
        # Like other forms' settings, a disabled timeout's values are dropped, not refused,
        # even when the wait sent would be refused for an enabled timeout.
        pytest.param(False, 59, None, False, id="disabled-drops-a-too-short-wait-and-the-route"),
        pytest.param(False, -1, None, False, id="disabled-drops-a-negative-wait-and-the-route"),
    ],
)
@pytest.mark.django_db
def test_timeout_settings_come_back_from_the_graph(
    editor, flow, member_only, sent_enabled, sent_seconds, expected_seconds, expected_route_kept
):
    give_up = python_node(flow, "Tell the customer it expired", 1)

    response = save_flow(
        editor,
        flow,
        human_approval_node_list=[
            human_node_payload(
                flow,
                approver_user_ids=[member_only.id],
                timeout_enabled=sent_enabled,
                timeout_seconds=sent_seconds,
                timeout_next_node_id=give_up.id,
            )
        ],
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    (node,) = stored_human_nodes(editor, flow)
    assert _timeout_settings(node) == {
        "timeout_enabled": sent_enabled,
        "timeout_seconds": expected_seconds,
        "timeout_next_node_id": give_up.id if expected_route_kept else None,
    }


@pytest.mark.parametrize(
    ("timeout_fields", "code", "message"),
    [
        pytest.param({}, "required", "Set how long to wait.", id="enabled-without-seconds"),
        pytest.param(
            {"timeout_seconds": None}, "required", "Set how long to wait.", id="enabled-with-null"
        ),
        pytest.param(
            {"timeout_seconds": 59}, "min_value", "Wait at least 1 minute.", id="59-seconds"
        ),
        pytest.param(
            {"timeout_seconds": 2_592_001},
            "max_value",
            "Wait at most 30 days.",
            id="30-days-and-1-second",
        ),
    ],
)
@pytest.mark.django_db
def test_an_enabled_timeout_outside_1_minute_to_30_days_refuses_the_save(
    editor, flow, member_only, timeout_fields, code, message
):
    flow.refresh_from_db()
    save_version_before = flow.save_version

    response = save_flow(
        editor,
        flow,
        human_approval_node_list=[
            human_node_payload(
                flow, approver_user_ids=[member_only.id], timeout_enabled=True, **timeout_fields
            )
        ],
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert [
        (item["attr"], item["code"], item["detail"]) for item in response.data["errors"]
    ] == [("human_approval_node_list.0.timeout_seconds", code, message)]
    flow.refresh_from_db()
    assert flow.save_version == save_version_before
    assert stored_human_nodes(editor, flow) == []


@pytest.mark.django_db
def test_duplicate_approver_ids_are_stored_once(editor, flow, member_only, admin_acme):
    response = save_flow(
        editor,
        flow,
        human_approval_node_list=[
            human_node_payload(
                flow, approver_user_ids=[member_only.id, admin_acme.id, member_only.id]
            )
        ],
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    (node,) = stored_human_nodes(editor, flow)
    assert sorted(node["approver_user_ids"]) == sorted([member_only.id, admin_acme.id])


# --- Approver changes need FLOWS:UPDATE, FLOWS:USE and MEMBERSHIPS:READ ------------------


@pytest.fixture
def stored_node(editor, flow, admin_acme, member_only) -> dict:
    """A Human approval node already in the flow, listing two members."""
    response = save_flow(
        editor,
        flow,
        human_approval_node_list=[
            human_node_payload(flow, approver_user_ids=[admin_acme.id, member_only.id])
        ],
    )
    assert response.status_code == status.HTTP_200_OK, response.content
    (node,) = stored_human_nodes(editor, flow)
    return node


def _edit_of(flow: Graph, node: dict, **fields) -> dict:
    """The save payload of `node` with `fields` changed, as the editor sends an edited node."""
    unchanged = {
        "id": node["id"],
        "node_name": node["node_name"],
        "approver_user_ids": node["approver_user_ids"],
    }
    return human_node_payload(flow, **{**unchanged, **fields})


def _adds_an_approver(flow, node, case):
    return [_edit_of(flow, node, approver_user_ids=[*node["approver_user_ids"], case["liam"].id])]


def _removes_an_approver(flow, node, case):
    return [_edit_of(flow, node, approver_user_ids=[case["member"].id])]


def _adds_a_new_node_with_approvers(flow, node, case):
    return [
        _edit_of(flow, node),
        human_node_payload(flow, node_name="Second approval", approver_user_ids=[case["member"].id]),
    ]


def _changes_only_the_message(flow, node, case):
    # The same approvers in another order are no change.
    return [
        _edit_of(
            flow,
            node,
            message="Approve the refund of 50 EUR?",
            approver_user_ids=list(reversed(node["approver_user_ids"])),
        )
    ]


@pytest.fixture
def approver_change_case(acme, member_only, role_member, django_user_model) -> dict:
    return {
        "member": member_only,
        "liam": add_member(django_user_model, acme, role_member, "liam@acme.example", "Liam Lee"),
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("grants", "denied_code"),
    [
        pytest.param(
            {ResourceType.FLOWS: FLOWS_EDITOR, ResourceType.MEMBERSHIPS: Permission.READ},
            APPROVERS_DENIED_CODE,
            id="without-flows-use",
        ),
        pytest.param(
            {ResourceType.FLOWS: FLOWS_EDITOR | Permission.USE},
            APPROVERS_NEED_MEMBER_VIEW_CODE,
            id="without-member-view",
        ),
    ],
)
@pytest.mark.parametrize(
    "build_nodes",
    [
        pytest.param(_adds_an_approver, id="adds-an-approver"),
        pytest.param(_removes_an_approver, id="removes-an-approver"),
        pytest.param(_adds_a_new_node_with_approvers, id="adds-a-new-node-with-approvers"),
    ],
)
def test_an_approver_change_without_flows_use_or_member_view_is_refused_and_writes_nothing(
    editor,
    flow,
    acme,
    stored_node,
    approver_change_case,
    custom_role_member,
    build_nodes,
    grants,
    denied_code,
):
    editor_without_access = custom_role_member(acme, grants, "approver-editor-without-access")
    flow.refresh_from_db()
    save_version_before = flow.save_version

    response = save_flow(
        org_client(editor_without_access, acme),
        flow,
        human_approval_node_list=build_nodes(flow, stored_node, approver_change_case),
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert response.data["errors"][0]["code"] == denied_code
    flow.refresh_from_db()
    assert flow.save_version == save_version_before
    (node,) = stored_human_nodes(editor, flow)
    assert sorted(node["approver_user_ids"]) == sorted(stored_node["approver_user_ids"])


@pytest.mark.django_db
def test_a_save_that_keeps_the_approvers_needs_no_flows_use_or_member_view(
    editor, flow, acme, stored_node, approver_change_case, custom_role_member
):
    # Neither FLOWS:USE nor MEMBERSHIPS:READ: a save that leaves the approvers alone passes anyway.
    editor_without_access = custom_role_member(
        acme, {ResourceType.FLOWS: FLOWS_EDITOR}, "message-editor-without-access"
    )

    response = save_flow(
        org_client(editor_without_access, acme),
        flow,
        human_approval_node_list=_changes_only_the_message(flow, stored_node, approver_change_case),
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    (node,) = stored_human_nodes(editor, flow)
    assert node["message"] == "Approve the refund of 50 EUR?"
    assert sorted(node["approver_user_ids"]) == sorted(stored_node["approver_user_ids"])


@pytest.mark.django_db
def test_an_approver_change_with_flows_update_use_and_member_view_is_saved(
    editor, flow, acme, stored_node, approver_change_case, custom_role_member
):
    editor_with_access = custom_role_member(
        acme,
        {
            ResourceType.FLOWS: FLOWS_EDITOR | Permission.USE,
            ResourceType.MEMBERSHIPS: Permission.READ,
        },
        "approver-editor-with-access",
    )

    response = save_flow(
        org_client(editor_with_access, acme),
        flow,
        human_approval_node_list=_adds_an_approver(flow, stored_node, approver_change_case),
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    (node,) = stored_human_nodes(editor, flow)
    assert sorted(node["approver_user_ids"]) == sorted(
        [*stored_node["approver_user_ids"], approver_change_case["liam"].id]
    )


@pytest.mark.django_db
def test_changing_approvers_needs_run_on_this_flow(
    editor, flow, acme, member_only, django_user_model
):
    # Edit on every flow; Run only on "Payouts" through the role's own rule on it.
    payouts, _start = flow_with_start(acme, "Payouts")
    role = make_role(
        acme,
        "Payouts runner",
        **{
            ResourceType.FLOWS.value: int(Permission.READ | Permission.UPDATE),
            ResourceType.MEMBERSHIPS.value: int(Permission.READ),
        },
    )
    give_rule(role, payouts, Permission.READ | Permission.UPDATE | Permission.USE)
    runner = add_member(django_user_model, acme, role, "payouts.runner@acme.example", "Pat Runner")
    client = org_client(runner, acme)

    saved = save_flow(
        client,
        payouts,
        human_approval_node_list=[human_node_payload(payouts, approver_user_ids=[member_only.id])],
    )
    refused = save_flow(
        client,
        flow,
        human_approval_node_list=[human_node_payload(flow, approver_user_ids=[member_only.id])],
    )

    assert saved.status_code == status.HTTP_200_OK, saved.content
    assert [node["approver_user_ids"] for node in stored_human_nodes(editor, payouts)] == [
        [member_only.id]
    ]
    assert refused.status_code == status.HTTP_403_FORBIDDEN, refused.content
    assert refused.data["errors"][0]["code"] == APPROVERS_DENIED_CODE
    assert stored_human_nodes(editor, flow) == []


@pytest.mark.django_db
def test_the_graph_lists_the_active_member_approvers_with_their_names(
    editor, flow, acme, admin_acme, member_only, role_member, django_user_model
):
    admin_acme.display_name = "  Zoe Admin  "
    admin_acme.save(update_fields=["display_name"])
    member_only.display_name = "   "
    member_only.save(update_fields=["display_name"])
    deactivated = add_member(django_user_model, acme, role_member, "gone@example.com", "Gone User")
    removed = add_member(django_user_model, acme, role_member, "left@example.com", "Left User")
    response = save_flow(
        editor,
        flow,
        human_approval_node_list=[
            human_node_payload(
                flow,
                approver_user_ids=[admin_acme.id, member_only.id, deactivated.id, removed.id],
            )
        ],
    )
    assert response.status_code == status.HTTP_200_OK, response.content
    deactivated.is_active = False
    deactivated.save(update_fields=["is_active"])
    OrganizationUser.objects.filter(user=removed, org=acme).delete()

    (node,) = stored_human_nodes(editor, flow)

    assert sorted(node["approvers"], key=lambda approver: approver["id"]) == sorted(
        [
            {"id": admin_acme.id, "name": "Zoe Admin", "email": admin_acme.email},
            {"id": member_only.id, "name": "Member Only Xorg", "email": member_only.email},
        ],
        key=lambda approver: approver["id"],
    )


@pytest.mark.django_db
def test_a_reader_without_member_view_gets_the_approver_ids_but_no_names_or_emails(
    flow, acme, stored_node, custom_role_member
):
    # Flows editor with USE, so the only thing missing is MEMBERSHIPS:READ.
    reader = custom_role_member(
        acme, {ResourceType.FLOWS: FLOWS_EDITOR | Permission.USE}, "approver-reader-no-member-view"
    )

    (node,) = stored_human_nodes(org_client(reader, acme), flow)

    assert node["approvers"] == []
    assert sorted(node["approver_user_ids"]) == sorted(stored_node["approver_user_ids"])


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("listed", "expected_on_save", "expected"),
    [
        pytest.param([], False, False, id="none-listed"),
        # Everyone is active when the node is saved; two leave afterwards.
        pytest.param(["left", "deactivated"], True, False, id="none-still-active"),
        pytest.param(["left", "deactivated", "active"], True, True, id="one-still-active"),
    ],
)
def test_the_graph_tells_every_reader_whether_a_node_has_an_active_approver(
    editor,
    flow,
    acme,
    role_member,
    django_user_model,
    custom_role_member,
    listed,
    expected_on_save,
    expected,
):
    members = {
        name: add_member(django_user_model, acme, role_member, f"{name}@acme.example", name)
        for name in ("active", "left", "deactivated")
    }
    response = save_flow(
        editor,
        flow,
        human_approval_node_list=[
            human_node_payload(
                flow,
                approver_user_ids=[members[name].id for name in listed],
                # Read-only: a sent value is ignored.
                has_active_approvers=not expected_on_save,
            )
        ],
    )
    assert response.status_code == status.HTTP_200_OK, response.content
    # The editor refreshes its warning from the save response.
    (saved_node,) = response.data["human_approval_node_list"]
    assert saved_node["has_active_approvers"] is expected_on_save
    OrganizationUser.objects.filter(user=members["left"], org=acme).delete()
    members["deactivated"].is_active = False
    members["deactivated"].save(update_fields=["is_active"])
    without_member_view = custom_role_member(
        acme, {ResourceType.FLOWS: Permission.READ}, "flow-reader-no-member-view"
    )

    (node,) = stored_human_nodes(editor, flow)
    (limited_node,) = stored_human_nodes(org_client(without_member_view, acme), flow)

    assert node["has_active_approvers"] is expected
    assert limited_node["has_active_approvers"] is expected
    assert limited_node["approvers"] == []
    assert "@acme.example" not in json.dumps(limited_node, default=str)
