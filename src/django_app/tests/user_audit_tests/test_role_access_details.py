"""The plain lines a role's audit record carries about what changed in the role's access."""

import pytest
from rest_framework import status

from rbac.models import Role, RoleFlowEntityPermission, RolePermission
from rbac.models.enums import Permission
from tables.models import Graph
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db

READ, UPDATE, DELETE, EXPORT = (
    int(Permission.READ),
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


@pytest.fixture
def admin_client(client_as, admin_acme):
    return client_as(admin_acme)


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
