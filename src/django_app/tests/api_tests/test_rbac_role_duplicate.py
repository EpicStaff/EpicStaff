"""Duplicating a role: what the copy holds, the ceiling on it, and who may make it."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework import status

from rbac.models import (
    OrganizationUser,
    Role,
    RoleFlowEntityPermission,
    RolePermission,
    RoleSecretEntityPermission,
)
from rbac.models.enums import Permission
from tables.models import Graph, Secret
from tables.services.recycle_bin.deleting import move_to_recycle_bin
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

READ, CREATE, UPDATE, DELETE, EXPORT, USE = (
    int(Permission.READ),
    int(Permission.CREATE),
    int(Permission.UPDATE),
    int(Permission.DELETE),
    int(Permission.EXPORT),
    int(Permission.USE),
)


def duplicate_url(role):
    return f"/api/admin/roles/{role.id}/duplicate/"


def make_role(org, name, auto_grant_off=(), **default_actions):
    role = Role.objects.create(name=name, org=org, is_built_in=False)
    for resource_type, mask in default_actions.items():
        RolePermission.objects.create(
            role=role,
            resource_type=resource_type,
            permissions=mask,
            allowed_permissions=mask,
            auto_grant_new_entities=resource_type not in auto_grant_off,
        )
    return role


def stored_access(role):
    return {
        resource_type: (permissions, auto_grant)
        for resource_type, permissions, auto_grant in RolePermission.objects.filter(
            role=role
        ).values_list("resource_type", "permissions", "auto_grant_new_entities")
        if permissions or not auto_grant
    }


def flow_rules(role):
    return dict(
        RoleFlowEntityPermission.objects.filter(role=role).values_list("graph_id", "permissions")
    )


def role_named(name):
    return Role.objects.get(name=name)


@pytest.fixture
def admin_client(client_as, admin_acme):
    return client_as(admin_acme)


@pytest.fixture
def support(acme):
    """The role being copied: View on flows, new-items setting off for secrets."""
    return make_role(acme, "Support", auto_grant_off=("secrets",), flows=READ, secrets=READ | USE)


def limited_client(client_as, django_user_model, role, email="limited-admin@example.com"):
    user = django_user_model.objects.create_user(email=email, password="StrongPass123!")
    OrganizationUser.objects.create(user=user, org=role.org, role=role)
    return client_as(user)


@pytest.fixture
def limited_role(acme):
    """The custom role of an admin who reads and creates roles and views and edits flows."""
    return make_role(acme, "Limited admin", roles=READ | CREATE, flows=READ | UPDATE, secrets=READ | USE)


@pytest.fixture
def limited_admin_client(client_as, django_user_model, limited_role):
    return limited_client(client_as, django_user_model, limited_role)


# ---- same organization ----


@pytest.mark.django_db
def test_duplicate_in_the_same_org_copies_rules(admin_client, support, acme):
    refund_bot = Graph.objects.create(name="Refund bot", org=acme)
    stripe_key = Secret.objects.create(name="STRIPE_KEY", value="ciphertext", org=acme)
    RoleFlowEntityPermission.objects.create(role=support, graph=refund_bot, permissions=READ | UPDATE)
    RoleSecretEntityPermission.objects.create(role=support, secret=stripe_key, permissions=0)

    response = admin_client.post(
        duplicate_url(support), {"name": "Support copy", "description": "Second line"}, format="json"
    )

    assert response.status_code == status.HTTP_201_CREATED, response.content
    body = response.json()
    copy = role_named("Support copy")
    assert (body["id"], body["name"], body["description"], body["org_id"], body["is_built_in"]) == (
        copy.id,
        "Support copy",
        "Second line",
        acme.id,
        False,
    )
    assert body["entity_permissions_copied"] is True
    assert stored_access(copy) == {"flows": (READ, True), "secrets": (READ | USE, False)}
    assert flow_rules(copy) == {refund_bot.id: READ | UPDATE}
    assert list(
        RoleSecretEntityPermission.objects.filter(role=copy).values_list("secret_id", "permissions")
    ) == [(stripe_key.id, 0)]
    # The computed mask holds what the copied rule gives beyond the Default Actions.
    assert RolePermission.objects.get(role=copy, resource_type="flows").allowed_permissions == READ | UPDATE
    # The source keeps its own access.
    assert flow_rules(support) == {refund_bot.id: READ | UPDATE}


@pytest.mark.django_db
def test_duplicate_copies_rules_on_binned_items(admin_client, support, acme):
    binned_bot = Graph.objects.create(name="Binned bot", org=acme)
    RoleFlowEntityPermission.objects.create(role=support, graph=binned_bot, permissions=READ | DELETE)
    move_to_recycle_bin(binned_bot, None)

    response = admin_client.post(duplicate_url(support), {"name": "Support copy"}, format="json")

    assert response.status_code == status.HTTP_201_CREATED, response.content
    assert flow_rules(role_named("Support copy")) == {binned_bot.id: READ | DELETE}


@pytest.mark.django_db
def test_duplicate_copies_rules_on_items_the_copier_cannot_see_or_is_refused_by_the_ceiling(
    limited_admin_client, limited_role, support, acme
):
    payroll_bot = Graph.objects.create(name="Payroll bot", org=acme)
    # Hidden from the copier: their role's own rule holds no action on it.
    RoleFlowEntityPermission.objects.create(role=limited_role, graph=payroll_bot, permissions=0)
    RoleFlowEntityPermission.objects.create(role=support, graph=payroll_bot, permissions=0)

    copied = limited_admin_client.post(duplicate_url(support), {"name": "Hiding copy"}, format="json")

    assert copied.status_code == status.HTTP_201_CREATED, copied.content
    assert flow_rules(role_named("Hiding copy")) == {payroll_bot.id: 0}

    RoleFlowEntityPermission.objects.filter(role=support).update(permissions=READ)
    refused = limited_admin_client.post(duplicate_url(support), {"name": "Viewing copy"}, format="json")

    assert refused.status_code == status.HTTP_403_FORBIDDEN, refused.content
    body = refused.json()
    assert body["code"] == "permission_escalation_denied"
    assert body["denied_entities"] == []
    assert body["hidden_denied_count"] == 1
    assert "Payroll" not in refused.content.decode()
    assert not Role.objects.filter(name="Viewing copy").exists()


@pytest.mark.django_db
def test_refused_duplicate_leaves_nothing_behind(limited_admin_client, acme):
    refund_bot = Graph.objects.create(name="Refund bot", org=acme)
    deleting = make_role(acme, "Deleting", flows=READ | DELETE)
    RoleFlowEntityPermission.objects.create(role=deleting, graph=refund_bot, permissions=READ)
    roles_before = Role.objects.count()
    rules_before = RoleFlowEntityPermission.objects.count()
    rows_before = RolePermission.objects.count()

    response = limited_admin_client.post(duplicate_url(deleting), {"name": "Deleting copy"}, format="json")

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert response.json()["code"] == "permission_escalation_denied"
    assert Role.objects.count() == roles_before
    assert RoleFlowEntityPermission.objects.count() == rules_before
    assert RolePermission.objects.count() == rows_before


@pytest.mark.django_db
@pytest.mark.parametrize(
    "source_setting_off, expected_status",
    [(False, status.HTTP_403_FORBIDDEN), (True, status.HTTP_201_CREATED)],
    ids=["copy-gives-new-flows", "copy-gives-no-new-flows"],
)
def test_copier_without_the_new_items_setting_cannot_copy_it_on(
    client_as, django_user_model, acme, source_setting_off, expected_status
):
    copier_role = make_role(acme, "No new flows", auto_grant_off=("flows",), roles=READ | CREATE, flows=READ)
    source = make_role(acme, "Flow reader", auto_grant_off=("flows",) if source_setting_off else (), flows=READ)

    response = limited_client(client_as, django_user_model, copier_role).post(
        duplicate_url(source), {"name": "Flow reader copy"}, format="json"
    )

    assert response.status_code == expected_status, response.content


@pytest.mark.django_db
def test_duplicate_query_count_does_not_grow_with_the_number_of_rules(admin_client, support, acme):
    flows = [Graph.objects.create(name=f"Bot {index}", org=acme) for index in range(6)]
    RoleFlowEntityPermission.objects.create(role=support, graph=flows[0], permissions=READ)

    with CaptureQueriesContext(connection) as one_rule:
        first = admin_client.post(duplicate_url(support), {"name": "One rule"}, format="json")
    RoleFlowEntityPermission.objects.bulk_create(
        [RoleFlowEntityPermission(role=support, graph=flow, permissions=READ) for flow in flows[1:]]
    )
    with CaptureQueriesContext(connection) as six_rules:
        second = admin_client.post(duplicate_url(support), {"name": "Six rules"}, format="json")

    assert first.status_code == second.status_code == status.HTTP_201_CREATED
    assert len(flow_rules(role_named("Six rules"))) == 6
    assert len(six_rules.captured_queries) == len(one_rule.captured_queries)


# ---- built-in source ----


@pytest.mark.django_db
def test_duplicate_of_a_built_in_role_is_a_custom_role_with_its_default_actions(
    admin_client, role_member, acme
):
    response = admin_client.post(
        duplicate_url(role_member), {"name": "Member copy", "org_id": acme.id}, format="json"
    )

    assert response.status_code == status.HTTP_201_CREATED, response.content
    assert response.json()["entity_permissions_copied"] is True
    copy = role_named("Member copy")
    assert (copy.is_built_in, copy.org_id) == (False, acme.id)
    member_defaults = dict(
        RolePermission.objects.filter(role=role_member).values_list("resource_type", "permissions")
    )
    copy_defaults = dict(RolePermission.objects.filter(role=copy).values_list("resource_type", "permissions"))
    assert copy_defaults == member_defaults


@pytest.mark.django_db
def test_duplicate_of_a_built_in_role_needs_the_organization(admin_client, role_member):
    response = admin_client.post(duplicate_url(role_member), {"name": "Member copy"}, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert not Role.objects.filter(name="Member copy").exists()


# ---- another organization ----


@pytest.mark.django_db
def test_duplicate_to_another_org_copies_defaults_and_checkboxes_only(
    client_as, superadmin, support, acme, beta
):
    refund_bot = Graph.objects.create(name="Refund bot", org=acme)
    RoleFlowEntityPermission.objects.create(role=support, graph=refund_bot, permissions=READ | UPDATE)

    response = client_as(superadmin).post(
        duplicate_url(support), {"name": "Support in Beta", "org_id": beta.id}, format="json"
    )

    assert response.status_code == status.HTTP_201_CREATED, response.content
    body = response.json()
    assert (body["org_id"], body["entity_permissions_copied"]) == (beta.id, False)
    copy = role_named("Support in Beta")
    assert copy.org_id == beta.id
    assert stored_access(copy) == {"flows": (READ, True), "secrets": (READ | USE, False)}
    assert flow_rules(copy) == {}
    assert RolePermission.objects.get(role=copy, resource_type="flows").allowed_permissions == READ


# ---- who may duplicate ----


@pytest.mark.django_db
def test_duplicate_of_a_role_the_caller_cannot_read_is_404(admin_client, beta):
    beta_role = make_role(beta, "Beta secret role", flows=READ)

    response = admin_client.post(duplicate_url(beta_role), {"name": "Stolen"}, format="json")

    assert response.status_code == status.HTTP_404_NOT_FOUND, response.content
    assert response.json()["code"] == "role_not_found"
    assert "Beta secret role" not in response.content.decode()
    assert not Role.objects.filter(name="Stolen").exists()


@pytest.mark.django_db
def test_duplicate_needs_roles_create(client_as, django_user_model, support, acme):
    reader_role = make_role(acme, "Role reader", roles=READ, flows=READ)

    response = limited_client(client_as, django_user_model, reader_role).post(
        duplicate_url(support), {"name": "Support copy"}, format="json"
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert not Role.objects.filter(name="Support copy").exists()


@pytest.mark.django_db
def test_duplicate_name_conflict_answers_role_name_conflict(admin_client, support, acme):
    make_role(acme, "Taken")

    response = admin_client.post(duplicate_url(support), {"name": "taken"}, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert response.json()["code"] == "role_name_conflict"
    assert Role.objects.filter(name__iexact="taken").count() == 1


@pytest.mark.django_db
def test_duplicate_validates_the_name(admin_client, support):
    response = admin_client.post(duplicate_url(support), {"name": "  "}, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
