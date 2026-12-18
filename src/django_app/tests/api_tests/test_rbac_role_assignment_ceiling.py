"""Over the API, nobody hands out more on a single item than they hold on it themselves:
neither by assigning a role to a member, nor by deleting a role its holders then leave,
nor by saving a role."""

import pytest
from rest_framework import status

from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models import OrganizationUser, Role, RoleFlowEntityPermission, RolePermission
from rbac.models.enums import Permission, ResourceType
from tables.models import Graph
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.error_envelope import error_codes, error_context

MEMBERSHIPS_URL = "/api/admin/memberships/"
ROLES_URL = "/api/admin/roles/"
EVERY_ACTION_ON_ROLES = Permission.CREATE | Permission.READ | Permission.UPDATE | Permission.DELETE


@pytest.fixture
def payroll(acme):
    return Graph.objects.create(name="Payroll", org=acme)


@pytest.fixture
def refund_bot(acme):
    return Graph.objects.create(name="Refund bot", org=acme)


@pytest.fixture
def team_lead(django_user_model, acme, role_org_admin, payroll):
    """Holds everything Org Admin holds, except that the flow "Payroll" is hidden from them."""
    role = Role.objects.create(name="Team lead", org=acme, is_built_in=False)
    RolePermission.objects.bulk_create(
        RolePermission(role=role, resource_type=row.resource_type, permissions=row.permissions)
        for row in role_org_admin.permissions_set.all()
    )
    RoleFlowEntityPermission.objects.create(role=role, graph=payroll, permissions=0)
    user = django_user_model.objects.create_user(
        email="team-lead@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=role)
    return user


@pytest.fixture
def newcomer(django_user_model):
    return django_user_model.objects.create_user(
        email="newcomer-ceiling@example.com", password="StrongPass123!"
    )


@pytest.fixture
def support_without_payroll(acme, payroll):
    """The custom role "Support": views flows, but not the flow "Payroll"."""
    role = Role.objects.create(name="Support", org=acme, is_built_in=False)
    RolePermission.objects.create(
        role=role, resource_type="flows", permissions=int(Permission.READ)
    )
    RoleFlowEntityPermission.objects.create(role=role, graph=payroll, permissions=0)
    return role


def add_member(client, organization, role, user):
    return client.post(
        MEMBERSHIPS_URL,
        {"org_id": organization.id, "role_id": role.id, "user_id": user.id},
        format="json",
    )


def change_role(client, membership, role):
    return client.patch(f"{MEMBERSHIPS_URL}{membership.id}/", {"role_id": role.id}, format="json")


# ---- assigning a role ----


@pytest.mark.django_db
def test_assign_role_refused_when_role_exceeds_assigner_on_one_item(
    client_as, team_lead, acme, role_member, role_viewer, newcomer
):
    """Member views every flow, the flow "Payroll" included, which the assigner cannot see."""
    membership = OrganizationUser.objects.create(user=newcomer, org=acme, role=role_viewer)
    custom_viewer = Role.objects.create(name="Reader", org=acme, is_built_in=False)
    RolePermission.objects.create(
        role=custom_viewer, resource_type="flows", permissions=int(Permission.READ)
    )

    for role in (role_member, custom_viewer):
        response = change_role(client_as(team_lead), membership, role)

        assert response.status_code == status.HTTP_403_FORBIDDEN
        body = response.json()
        assert error_codes(body)[0] == "permission_escalation_denied"
        assert error_context(body)["denied_entities"] == []
        assert error_context(body)["has_hidden_denied_entities"] is True
        assert "Payroll" not in response.content.decode()
    membership.refresh_from_db()
    assert membership.role == role_viewer


@pytest.mark.django_db
def test_add_member_refused_when_role_exceeds_assigner_on_one_item(
    client_as, team_lead, acme, role_member, newcomer
):
    response = add_member(client_as(team_lead), acme, role_member, newcomer)

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert error_codes(response.json())[0] == "permission_escalation_denied"
    assert not OrganizationUser.objects.filter(user=newcomer).exists()


@pytest.mark.django_db
def test_assign_role_allowed_when_within_on_every_item(
    client_as, team_lead, acme, role_viewer, support_without_payroll, newcomer, django_user_model
):
    membership = OrganizationUser.objects.create(user=newcomer, org=acme, role=role_viewer)
    another = django_user_model.objects.create_user(
        email="another-ceiling@example.com", password="StrongPass123!"
    )

    changed = change_role(client_as(team_lead), membership, support_without_payroll)
    added = add_member(client_as(team_lead), acme, support_without_payroll, another)

    assert changed.status_code == status.HTTP_200_OK, changed.json()
    assert added.status_code == status.HTTP_201_CREATED, added.json()
    membership.refresh_from_db()
    assert membership.role == support_without_payroll


@pytest.mark.django_db
def test_superadmin_and_built_in_org_admin_pass(
    client_as, admin_acme, superadmin, acme, payroll, role_member, role_viewer, newcomer
):
    """A role with a rule of its own on a flow is theirs to assign, like any built-in one."""
    reviewers = Role.objects.create(name="Reviewers", org=acme, is_built_in=False)
    RoleFlowEntityPermission.objects.create(
        role=reviewers, graph=payroll, permissions=int(Permission.READ | Permission.UPDATE)
    )
    membership = OrganizationUser.objects.create(user=newcomer, org=acme, role=role_viewer)

    for assigner in (admin_acme, superadmin):
        for role in (role_member, reviewers):
            response = change_role(client_as(assigner), membership, role)
            assert response.status_code == status.HTTP_200_OK, response.json()


@pytest.mark.django_db
def test_assigning_in_another_organization_stays_not_found(
    client_as, team_lead, beta, role_viewer, newcomer
):
    membership = OrganizationUser.objects.create(user=newcomer, org=beta, role=role_viewer)

    response = change_role(client_as(team_lead), membership, role_viewer)

    assert response.status_code == status.HTTP_404_NOT_FOUND


# ---- assigning a role that applies its Default Actions to new items ----


@pytest.fixture
def assigner_of(custom_role_user, admin_acme, superadmin, acme):
    """Factory -> an assigner by name; a "shift lead" manages members and views flows."""

    def shift_lead(applies_to_new_flows):
        user = custom_role_user(
            acme,
            "shift-lead-ceiling@example.com",
            {ResourceType.MEMBERSHIPS: EVERY_ACTION_ON_ROLES, ResourceType.FLOWS: Permission.READ},
        )
        own_role = OrganizationUser.objects.get(user=user, org=acme).role
        RolePermission.objects.filter(role=own_role, resource_type="flows").update(
            auto_grant_new_entities=applies_to_new_flows
        )
        return user

    assigners = {
        "shift lead, setting off": lambda: shift_lead(False),
        "shift lead, setting on": lambda: shift_lead(True),
        "built-in org admin": lambda: admin_acme,
        "superadmin": lambda: superadmin,
    }
    return lambda name: assigners[name]()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("assigner", "expected_status"),
    [
        ("shift lead, setting off", status.HTTP_403_FORBIDDEN),
        ("shift lead, setting on", status.HTTP_200_OK),
        ("built-in org admin", status.HTTP_200_OK),
        ("superadmin", status.HTTP_200_OK),
    ],
)
def test_assigning_a_role_that_views_new_flows_needs_the_same_of_the_assigner(
    client_as, assigner_of, acme, newcomer, assigner, expected_status
):
    """The role "Reader" views the flows other roles create later. A shift lead whose own
    Default Actions do not apply to new flows would hand out more than they hold."""
    night_shift = Role.objects.create(name="Night shift", org=acme, is_built_in=False)
    reader = Role.objects.create(name="Reader", org=acme, is_built_in=False)
    RolePermission.objects.create(
        role=reader, resource_type="flows", permissions=int(Permission.READ)
    )
    membership = OrganizationUser.objects.create(user=newcomer, org=acme, role=night_shift)

    response = change_role(client_as(assigner_of(assigner)), membership, reader)

    assert response.status_code == expected_status, response.json()
    membership.refresh_from_db()
    if expected_status == status.HTTP_403_FORBIDDEN:
        body = response.json()
        assert error_codes(body)[0] == "permission_escalation_denied"
        assert (error_context(body)["denied_entities"], error_context(body)["has_hidden_denied_entities"]) == ([], False)
        assert membership.role == night_shift
    else:
        assert membership.role == reader


# ---- deleting a role: its holders land on the built-in Viewer role ----


@pytest.fixture
def interns(acme):
    """The custom role "Interns", which holds nothing."""
    return Role.objects.create(name="Interns", org=acme, is_built_in=False)


def delete_role(client, role, *, preview=False):
    return client.delete(f"{ROLES_URL}{role.id}/{'?dry_run=true' if preview else ''}")


@pytest.mark.django_db
@pytest.mark.parametrize("preview", [False, True], ids=["delete", "preview"])
def test_deleting_a_role_does_not_reassign_holders_beyond_the_deleter(
    client_as, team_lead, acme, interns, newcomer, preview
):
    """Viewer views every flow, the flow "Payroll" included, which the deleter cannot see."""
    membership = OrganizationUser.objects.create(user=newcomer, org=acme, role=interns)

    response = delete_role(client_as(team_lead), interns, preview=preview)

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.json()
    body = response.json()
    assert error_codes(body)[0] == "permission_escalation_denied"
    assert (error_context(body)["denied_entities"], error_context(body)["has_hidden_denied_entities"]) == ([], True)
    assert "Payroll" not in response.content.decode()
    assert Role.objects.filter(pk=interns.pk).exists()
    membership.refresh_from_db()
    assert membership.role == interns


@pytest.mark.django_db
def test_deleting_a_role_nobody_holds_is_not_held_to_the_ceiling(client_as, team_lead, interns):
    previewed = delete_role(client_as(team_lead), interns, preview=True)
    deleted = delete_role(client_as(team_lead), interns)

    assert previewed.status_code == status.HTTP_200_OK, previewed.json()
    assert deleted.status_code == status.HTTP_200_OK, deleted.json()
    assert deleted.json() == {"reassigned_count": 0}
    assert not Role.objects.filter(pk=interns.pk).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("deleter", ["admin_acme", "superadmin"])
def test_built_in_org_admin_and_superadmin_delete_a_held_role_and_its_holders_become_viewers(
    request, client_as, acme, payroll, interns, newcomer, role_viewer, deleter
):
    membership = OrganizationUser.objects.create(user=newcomer, org=acme, role=interns)

    response = delete_role(client_as(request.getfixturevalue(deleter)), interns)

    assert response.status_code == status.HTTP_200_OK, response.json()
    assert response.json() == {"reassigned_count": 1}
    assert not Role.objects.filter(pk=interns.pk).exists()
    membership.refresh_from_db()
    assert membership.role == role_viewer


# ---- saving a role ----


@pytest.fixture
def role_manager(custom_role_user, acme, refund_bot):
    """Manages roles and edits flows, but only views the flow "Refund bot"."""
    user = custom_role_user(
        acme,
        "role-manager-ceiling@example.com",
        {
            ResourceType.ROLES: EVERY_ACTION_ON_ROLES,
            ResourceType.FLOWS: Permission.READ | Permission.UPDATE,
        },
    )
    role = OrganizationUser.objects.get(user=user, org=acme).role
    RoleFlowEntityPermission.objects.create(
        role=role, graph=refund_bot, permissions=int(Permission.READ)
    )
    return user


@pytest.mark.django_db
def test_saving_a_rule_beyond_the_callers_own_actions_on_the_item_is_403(
    client_as, role_manager, acme, refund_bot
):
    support = Role.objects.create(name="Support", org=acme, is_built_in=False)

    response = client_as(role_manager).patch(
        f"{ROLES_URL}{support.id}/",
        {
            "name": "Support renamed",
            "entity_permission_changes": [
                {"entity_kind": "flow", "entity_id": refund_bot.id, "actions": ["read", "update"]}
            ],
        },
        format="json",
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN
    body = response.json()
    assert error_codes(body)[0] == "permission_escalation_denied"
    assert error_context(body)["denied_entities"] == [
        {"entity_type": "flow", "id": refund_bot.id, "name": "Refund bot", "action": "update"}
    ]
    assert error_context(body)["has_hidden_denied_entities"] is False
    assert not RoleFlowEntityPermission.objects.filter(role=support).exists()
    support.refresh_from_db()
    assert support.name == "Support"


@pytest.mark.django_db
def test_saving_a_rule_within_the_callers_own_actions_on_the_item_is_saved(
    client_as, role_manager, acme, refund_bot
):
    support = Role.objects.create(name="Support", org=acme, is_built_in=False)

    response = client_as(role_manager).patch(
        f"{ROLES_URL}{support.id}/",
        {
            "entity_permission_changes": [
                {"entity_kind": "flow", "entity_id": refund_bot.id, "actions": ["read"]}
            ]
        },
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.json()
    assert RoleFlowEntityPermission.objects.get(role=support).permissions == int(Permission.READ)


def create_editors(client, organization, **extra):
    """Create the role "Editors" with View and Edit as its Default Actions on flows."""
    return client.post(
        ROLES_URL,
        {
            "org_id": organization.id,
            "name": "Editors",
            "permissions": [{"resource_type": "flows", "actions": ["read", "update"]}],
            **extra,
        },
        format="json",
    )


@pytest.mark.django_db
def test_creating_a_role_with_default_actions_alone_gives_nothing_on_a_flow_beyond_the_caller(
    client_as, role_manager, acme, refund_bot
):
    """The caller only views the flow "Refund bot"; the Default Actions of a new role
    reach the flows created from now on, not "Refund bot"."""
    response = create_editors(client_as(role_manager), acme)

    assert response.status_code == status.HTTP_201_CREATED, response.json()
    editors = Role.objects.get(name="Editors", org=acme)
    resolver = EntityPermissionResolver(EffectivePermissions.from_role(editors), acme.id)
    assert resolver.mask_of(kind_for("flow"), refund_bot) == 0


@pytest.mark.django_db
def test_creating_a_role_that_gives_actions_on_every_flow_beyond_the_caller_is_403(
    client_as, role_manager, acme, refund_bot
):
    response = create_editors(
        client_as(role_manager),
        acme,
        give_actions_everywhere=[{"entity_kind": "flow", "actions": ["read", "update"]}],
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN
    body = response.json()
    assert error_codes(body)[0] == "permission_escalation_denied"
    assert error_context(body)["denied_entities"] == [
        {"entity_type": "flow", "id": refund_bot.id, "name": "Refund bot", "action": "update"}
    ]
    assert error_context(body)["has_hidden_denied_entities"] is False
    assert not Role.objects.filter(name="Editors").exists()


@pytest.mark.django_db
def test_creating_a_role_with_the_checkbox_on_needs_it_on_the_callers_role(
    client_as, role_manager, acme
):
    """The caller's own Default Actions do not apply to new flows, so a role they create
    may not apply its Default Actions to new flows either."""
    own_role = OrganizationUser.objects.get(user=role_manager, org=acme).role
    RolePermission.objects.filter(role=own_role, resource_type="flows").update(
        auto_grant_new_entities=False
    )

    def create(name, **setting):
        flows = {"resource_type": "flows", "actions": ["read"], **setting}
        return client_as(role_manager).post(
            ROLES_URL, {"org_id": acme.id, "name": name, "permissions": [flows]}, format="json"
        )

    with_it_on = create("Readers")
    with_it_off = create("Readers of today", auto_grant_new_entities=False)

    assert with_it_on.status_code == status.HTTP_403_FORBIDDEN
    refusal = with_it_on.json()
    assert error_codes(refusal)[0] == "permission_escalation_denied"
    # The same keys as a refusal about items, empty.
    assert (error_context(refusal)["denied_entities"], error_context(refusal)["has_hidden_denied_entities"]) == ([], False)
    assert not Role.objects.filter(name="Readers").exists()
    assert with_it_off.status_code == status.HTTP_201_CREATED, with_it_off.json()


@pytest.mark.django_db
def test_default_actions_beyond_the_callers_own_are_refused_in_the_same_shape(
    client_as, role_manager, acme
):
    """The caller holds nothing on secrets; the refusal is about no single item."""
    support = Role.objects.create(name="Support", org=acme, is_built_in=False)

    response = client_as(role_manager).patch(
        f"{ROLES_URL}{support.id}/",
        {"permissions": [{"resource_type": "secrets", "actions": ["read"]}]},
        format="json",
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN
    body = response.json()
    assert error_codes(body)[0] == "permission_escalation_denied"
    assert (error_context(body)["denied_entities"], error_context(body)["has_hidden_denied_entities"]) == ([], False)
    assert not RolePermission.objects.filter(role=support).exists()


@pytest.mark.django_db
def test_an_invalid_save_is_answered_400_before_the_ceiling(client_as, role_manager, acme):
    """Secrets are beyond the caller, and Delete without View is no valid set of actions."""
    support = Role.objects.create(name="Support", org=acme, is_built_in=False)

    response = client_as(role_manager).patch(
        f"{ROLES_URL}{support.id}/",
        {"permissions": [{"resource_type": "secrets", "actions": ["delete"]}]},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert not RolePermission.objects.filter(role=support).exists()
