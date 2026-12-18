"""The plain lines a role's audit record carries about what changed in the role's access."""

import pytest
from rest_framework import status

from rbac.models import (
    OrganizationUser,
    Role,
    RoleFileEntityPermission,
    RoleFlowEntityPermission,
    RolePermission,
)
from rbac.models.enums import Permission
from tables.models import Graph
from tables.services.recycle_bin.deleting import move_to_recycle_bin
from tests.entity_permission_fixtures import *  # noqa: F401,F403
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db

READ, CREATE, UPDATE, DELETE, EXPORT = (
    int(Permission.READ),
    int(Permission.CREATE),
    int(Permission.UPDATE),
    int(Permission.DELETE),
    int(Permission.EXPORT),
)
# An audit record holds at most this many lines, the last one counting the rest.
MAX_LINES = 200


@pytest.fixture
def support(acme):
    """A custom role that views and exports every flow by default."""
    role = Role.objects.create(name="Support", org=acme, is_built_in=False)
    RolePermission.objects.create(
        role=role, resource_type="flows", permissions=READ | EXPORT, allowed_permissions=READ | EXPORT
    )
    return role


def role_url(role):
    return f"/api/admin/roles/{role.id}/"


def own_rule(flow, actions):
    return {"entity_kind": "flow", "entity_id": flow.pk, "actions": actions}


def patch_role(client, role, body, capture):
    with capture(execute=True):
        response = client.patch(role_url(role), body, format="json")
    assert response.status_code == status.HTTP_200_OK, response.content
    return response


def test_role_update_records_one_line_per_change(
    admin_client, support, acme, sent_events, django_capture_on_commit_callbacks
):
    refund_bot = Graph.objects.create(name="Refund bot", org=acme)
    billing_bot = Graph.objects.create(name="Billing bot", org=acme)
    old_bot = Graph.objects.create(name="Old bot", org=acme)
    RoleFlowEntityPermission.objects.create(role=support, graph=refund_bot, permissions=READ)
    RoleFlowEntityPermission.objects.create(role=support, graph=old_bot, permissions=READ)

    patch_role(
        admin_client,
        support,
        {
            "permissions": [
                {
                    "resource_type": "flows",
                    "actions": ["read", "update"],
                    "auto_grant_new_entities": False,
                }
            ],
            "entity_permission_changes": [
                own_rule(refund_bot, ["read", "update"]),
                own_rule(billing_bot, ["read", "delete"]),
                own_rule(old_bot, None),
            ],
            "keep_existing_item_actions": True,
        },
        django_capture_on_commit_callbacks,
    )

    assert [(event.action, event.target_id) for event in sent_events] == [
        ("updated", str(support.id))
    ]
    assert sent_events[0].details == [
        "Default Actions for flows: + Edit, − Export",
        "Apply Default Actions to new flows: off",
        'Flow "Refund bot": + Edit',
        'Flow "Billing bot": set to View, Delete',
        'Flow "Old bot": reset to default',
    ]


def test_folder_reset_with_the_rules_inside_is_one_line_telling_no_number_of_hidden_rules(
    django_user_model, acme, sent_events, django_capture_on_commit_callbacks
):
    edited = make_role(acme, "Files support", files=READ)
    saver_role = make_role(acme, "Files admin", roles=READ | UPDATE, files=READ)
    hr, plan, hidden = store(acme, "hr/", "hr/plan.csv", "hr/pay.csv")
    RoleFileEntityPermission.objects.create(role=saver_role, storage_file=hidden, permissions=0)
    for item in (hr, plan, hidden):
        RoleFileEntityPermission.objects.create(role=edited, storage_file=item, permissions=READ)
    saver = django_user_model.objects.create_user(email="files-admin@example.com", password="StrongPass123!")
    OrganizationUser.objects.create(user=saver, org=acme, role=saver_role)
    reset = {"entity_kind": "file", "entity_id": hr.id, "actions": None, "include_inside": True}

    patch_role(client_of(saver, acme), edited, {"entity_permission_changes": [reset]}, django_capture_on_commit_callbacks)

    # Only the rule the saver can view is counted; the hidden one is told without a number.
    (line,) = sent_events[0].details
    assert_tells_of_hidden_items_without_a_number(line, 'File "hr": reset to default, and 1 rule inside it ')


def test_update_of_per_item_rules_alone_is_recorded_as_updated(
    admin_client, support, acme, sent_events, django_capture_on_commit_callbacks
):
    refund_bot = Graph.objects.create(name="Refund bot", org=acme)

    patch_role(
        admin_client,
        support,
        {"entity_permission_changes": [own_rule(refund_bot, [])]},
        django_capture_on_commit_callbacks,
    )

    assert [(event.action, event.details) for event in sent_events] == [
        ("updated", ['Flow "Refund bot": set to no actions'])
    ]


def test_rename_alone_carries_no_lines(
    admin_client, support, sent_events, django_capture_on_commit_callbacks
):
    patch_role(admin_client, support, {"name": "Helpdesk"}, django_capture_on_commit_callbacks)

    assert [(event.action, event.details) for event in sent_events] == [("renamed", [])]


def test_role_creation_records_its_access(
    admin_client, acme, sent_events, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        response = admin_client.post(
            "/api/admin/roles/",
            {
                "org_id": acme.id,
                "name": "Auditor",
                "permissions": [{"resource_type": "flows", "actions": ["read", "export"]}],
            },
            format="json",
        )

    assert response.status_code == status.HTTP_201_CREATED, response.content
    assert [(event.action, event.details) for event in sent_events] == [
        ("created", ["Default Actions for flows: + View, + Export"])
    ]


def test_dry_run_of_an_access_change_records_nothing(
    admin_client, support, acme, sent_events, django_capture_on_commit_callbacks
):
    refund_bot = Graph.objects.create(name="Refund bot", org=acme)

    with django_capture_on_commit_callbacks(execute=True):
        response = admin_client.patch(
            f"{role_url(support)}?dry_run=true",
            {
                "permissions": [{"resource_type": "flows", "actions": ["read"]}],
                "entity_permission_changes": [own_rule(refund_bot, ["read", "update"])],
                "keep_existing_item_actions": True,
            },
            format="json",
        )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.json()["summary"][:2] == [
        "Default Actions for flows: − Export",
        'Flow "Refund bot": set to View, Edit',
    ]
    assert sent_events == []


def test_no_actions_rules_written_at_creation_are_not_logged(
    admin_client, support, acme, sent_events, django_capture_on_commit_callbacks
):
    RolePermission.objects.filter(role=support, resource_type="flows").update(
        auto_grant_new_entities=False
    )

    with django_capture_on_commit_callbacks(execute=True):
        response = admin_client.post(
            "/api/graphs/",
            {"name": "Refund bot"},
            format="json",
            HTTP_X_ORGANIZATION_ID=str(acme.id),
        )

    assert response.status_code == status.HTTP_201_CREATED, response.content
    flow_id = response.json()["id"]
    # The rule that hides the new flow from Support is written...
    assert RoleFlowEntityPermission.objects.filter(
        role=support, graph_id=flow_id, permissions=0
    ).exists()
    # ...as part of the flow's creation: only the flow is recorded.
    assert [(event.action, event.target_type, event.details) for event in sent_events] == [
        ("created", "flow", [])
    ]


@pytest.mark.parametrize(
    ("changed_flows", "expected_tail"),
    [
        (MAX_LINES, 'Flow "Flow 200": set to no actions'),
        (MAX_LINES + 1, "… and 2 more changes"),
        (MAX_LINES + 50, "… and 51 more changes"),
    ],
    ids=["at-the-cap", "one-over", "far-over"],
)
def test_more_than_200_changes_are_capped(
    changed_flows,
    expected_tail,
    admin_client,
    support,
    acme,
    sent_events,
    django_capture_on_commit_callbacks,
):
    flows = Graph.objects.bulk_create(
        [Graph(name=f"Flow {number}", org=acme) for number in range(1, changed_flows + 1)]
    )

    patch_role(
        admin_client,
        support,
        {"entity_permission_changes": [own_rule(flow, []) for flow in flows]},
        django_capture_on_commit_callbacks,
    )

    (event,) = sent_events
    assert len(event.details) == MAX_LINES
    assert event.details[:-1] == [
        f'Flow "Flow {number}": set to no actions' for number in range(1, MAX_LINES)
    ]
    assert event.details[-1] == expected_tail


def test_removing_an_action_everywhere_is_one_line_telling_no_number_of_hidden_items(
    django_user_model, acme, sent_events, django_capture_on_commit_callbacks
):
    edited = make_role(acme, "Files support", files=READ)
    saver_role = make_role(acme, "Files admin", roles=READ | UPDATE, files=READ | UPDATE)
    plan, hidden = store(acme, "hr/plan.csv", "hr/pay.csv")
    RoleFileEntityPermission.objects.create(role=saver_role, storage_file=hidden, permissions=0)
    for item in (plan, hidden):
        RoleFileEntityPermission.objects.create(role=edited, storage_file=item, permissions=READ | UPDATE)
    saver = django_user_model.objects.create_user(email="files-admin@example.com", password="StrongPass123!")
    OrganizationUser.objects.create(user=saver, org=acme, role=saver_role)
    body = {"remove_actions_everywhere": [{"entity_kind": "file", "actions": ["update"]}]}

    patch_role(client_of(saver, acme), edited, body, django_capture_on_commit_callbacks)

    ((action, (line,)),) = [(event.action, event.details) for event in sent_events]
    assert action == "updated"
    assert_tells_of_hidden_items_without_a_number(line, "Removed Edit from 1 file ")


def test_default_actions_change_alone_is_one_record_that_names_no_flow(
    admin_client, support, acme, sent_events, django_capture_on_commit_callbacks
):
    """The save writes a rule for each flow so that it keeps View and Export."""
    for name in ("Refund bot", "Billing bot", "Old bot"):
        Graph.objects.create(name=name, org=acme)

    patch_role(
        admin_client,
        support,
        {
            "permissions": [{"resource_type": "flows", "actions": ["read"]}],
            "keep_existing_item_actions": True,
        },
        django_capture_on_commit_callbacks,
    )

    assert [(event.action, event.details) for event in sent_events] == [
        ("updated", ["Default Actions for flows: − Export", "Existing flows keep their actions."])
    ]


def test_role_duplicate_records_its_source_and_counts_the_copied_rules(
    django_user_model, acme, sent_events, django_capture_on_commit_callbacks
):
    source = make_role(acme, "Support", flows=READ | EXPORT, auto_grant_off=("secrets",), secrets=READ)
    saver_role = make_role(acme, "Role copier", roles=READ | CREATE, flows=READ | EXPORT | UPDATE, secrets=READ)
    refund_bot = Graph.objects.create(name="Refund bot", org=acme)
    payroll_bot = Graph.objects.create(name="Payroll bot", org=acme)
    RoleFlowEntityPermission.objects.create(role=saver_role, graph=payroll_bot, permissions=0)
    RoleFlowEntityPermission.objects.create(role=source, graph=refund_bot, permissions=READ | UPDATE)
    RoleFlowEntityPermission.objects.create(role=source, graph=payroll_bot, permissions=0)
    saver = django_user_model.objects.create_user(email="role-copier@example.com", password="StrongPass123!")
    OrganizationUser.objects.create(user=saver, org=acme, role=saver_role)

    with django_capture_on_commit_callbacks(execute=True):
        response = client_of(saver, acme).post(
            f"{role_url(source)}duplicate/", {"name": "Support copy"}, format="json"
        )

    assert response.status_code == status.HTTP_201_CREATED, response.content
    ((action, details),) = [(event.action, event.details) for event in sent_events]
    assert action == "created"
    assert details[:-1] == [
        'Copied from role "Support"',
        "Default Actions for flows: + View, + Export",
        "Default Actions for secrets: + View",
        "Apply Default Actions to new secrets: off",
    ]
    # The rule on "Payroll bot", hidden from the copier, is told without a number.
    assert_tells_of_hidden_items_without_a_number(details[-1], "Copied 1 own rule ")


@pytest.mark.parametrize(
    ("saver_flow_actions", "expected_line"),
    # None: the line tells of rules on hidden items alone, without a number.
    [(READ, "Copied 1 own rule."), (0, None)],
)
def test_role_duplicate_counts_a_rule_on_a_binned_item_by_what_the_saver_could_view(
    django_user_model,
    acme,
    sent_events,
    django_capture_on_commit_callbacks,
    saver_flow_actions,
    expected_line,
):
    source = make_role(acme, "Support", flows=READ)
    saver_role = make_role(acme, "Role copier", roles=READ | CREATE, flows=READ)
    binned_bot = Graph.objects.create(name="Binned bot", org=acme)
    RoleFlowEntityPermission.objects.create(role=saver_role, graph=binned_bot, permissions=saver_flow_actions)
    RoleFlowEntityPermission.objects.create(role=source, graph=binned_bot, permissions=READ if saver_flow_actions else 0)
    move_to_recycle_bin(binned_bot, None)
    saver = django_user_model.objects.create_user(email="role-copier@example.com", password="StrongPass123!")
    OrganizationUser.objects.create(user=saver, org=acme, role=saver_role)

    with django_capture_on_commit_callbacks(execute=True):
        response = client_of(saver, acme).post(
            f"{role_url(source)}duplicate/", {"name": "Support copy"}, format="json"
        )

    assert response.status_code == status.HTTP_201_CREATED, response.content
    if expected_line is None:
        assert_tells_of_hidden_items_without_a_number(sent_events[0].details[-1], "Copied ")
    else:
        assert sent_events[0].details[-1] == expected_line
