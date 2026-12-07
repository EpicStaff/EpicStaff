import uuid

import pytest
from django.utils import timezone

from rbac.models import ApiKey, OrganizationUser
from rbac.governance.memberships import MembershipManagementService
from tables.graph_versioning.services import GraphVersioningService
from tables.models import Graph, GraphNote, GraphVersion, Label
from tables.models.flow_assistant_models import FlowAssistant, FlowAssistantConversation

from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

svc = MembershipManagementService()


# ---- list ----


@pytest.mark.django_db
def test_list_filters_by_role_and_status(
    admin_acme, acme, role_member, django_user_model
):
    inactive = django_user_model.objects.create_user(
        email="inact@x.com", password="StrongPass123!", is_active=False
    )
    OrganizationUser.objects.create(user=inactive, org=acme, role=role_member)
    members = list(
        svc.list_memberships(actor=admin_acme, org_ids=None, role_id=role_member.id)
    )
    assert {m.user_id for m in members} == {inactive.id}
    active = list(
        svc.list_memberships(actor=admin_acme, org_ids=None, status_value="active")
    )
    assert inactive.id not in {m.user_id for m in active}


# ---- remove ----


@pytest.mark.django_db
def test_remove_member_releases_authorship_in_that_org(
    admin_acme, acme, beta, role_member, django_user_model
):
    bob = django_user_model.objects.create_user(
        email="rm-author@x.com", password="StrongPass123!"
    )
    membership = OrganizationUser.objects.create(user=bob, org=acme, role=role_member)
    OrganizationUser.objects.create(user=bob, org=beta, role=role_member)
    acme_flow = Graph.objects.create(name="bob-acme-flow", org=acme, created_by=bob)
    acme_label = Label.objects.create(name="bob-acme-label", org=acme, created_by=bob)
    beta_flow = Graph.objects.create(name="bob-beta-flow", org=beta, created_by=bob)
    acme_note = GraphNote.objects.create(graph=acme_flow, content="acme", created_by=bob)
    beta_note = GraphNote.objects.create(graph=beta_flow, content="beta", created_by=bob)

    svc.remove_member(actor=admin_acme, membership_id=membership.id)

    acme_flow.refresh_from_db()
    acme_label.refresh_from_db()
    beta_flow.refresh_from_db()
    acme_note.refresh_from_db()
    beta_note.refresh_from_db()
    assert acme_flow.created_by_id is None
    assert acme_label.created_by_id is None
    assert acme_note.created_by_id is None
    assert beta_flow.created_by_id == bob.id
    assert beta_note.created_by_id == bob.id


@pytest.mark.django_db
def test_remove_member_scrubs_them_from_that_orgs_version_snapshots_only(
    admin_acme, acme, beta, role_member, django_user_model
):
    bob = django_user_model.objects.create_user(
        email="rm-versions@x.com", password="StrongPass123!"
    )
    membership = OrganizationUser.objects.create(user=bob, org=acme, role=role_member)
    OrganizationUser.objects.create(user=bob, org=beta, role=role_member)
    acme_flow = Graph.objects.create(name="bob-acme-versioned", org=acme)
    beta_flow = Graph.objects.create(name="bob-beta-versioned", org=beta)
    acme_note = GraphNote.objects.create(graph=acme_flow, content="acme", created_by=bob)
    GraphNote.objects.create(graph=beta_flow, content="beta", created_by=bob)
    acme_version = GraphVersioningService().save_version(acme_flow, name="acme-v1")
    beta_version = GraphVersioningService().save_version(beta_flow, name="beta-v1")

    svc.remove_member(actor=admin_acme, membership_id=membership.id)

    acme_snapshot = GraphVersion.objects.get(pk=acme_version.pk).snapshot
    acme_note_entry = acme_snapshot["node_authorship"][str(acme_note.id)]
    assert acme_note_entry["created_by"] is None
    assert acme_note_entry["created_at"] == acme_note.created_at.isoformat()
    beta_snapshot = GraphVersion.objects.get(pk=beta_version.pk).snapshot
    assert {entry["created_by"] for entry in beta_snapshot["node_authorship"].values()} == {bob.id}


@pytest.mark.django_db
def test_remove_member_deletes_their_api_keys_in_that_org_only(
    admin_acme, acme, beta, role_member, django_user_model, issue_api_key
):
    bob = django_user_model.objects.create_user(
        email="rm-keys@x.com", password="StrongPass123!"
    )
    membership = OrganizationUser.objects.create(user=bob, org=acme, role=role_member)
    OrganizationUser.objects.create(user=bob, org=beta, role=role_member)
    _, acme_key = issue_api_key(user=bob, org=acme)
    _, beta_key = issue_api_key(user=bob, org=beta)
    _, colleague_key = issue_api_key(user=admin_acme, org=acme)

    svc.remove_member(actor=admin_acme, membership_id=membership.id)

    assert not ApiKey.objects.filter(pk=acme_key.pk).exists()
    assert ApiKey.objects.filter(pk=beta_key.pk).exists()
    assert ApiKey.objects.filter(pk=colleague_key.pk).exists()


def _conversation(user, org, **fields):
    graph = Graph.objects.create(name=f"assistant-flow-{uuid.uuid4()}", org=org)
    return FlowAssistantConversation.objects.create(
        flow_assistant=FlowAssistant.objects.create(graph=graph), user=user, **fields
    )


@pytest.mark.django_db
def test_remove_member_deletes_their_assistant_conversations_in_that_org_only(
    admin_acme, acme, beta, role_member, django_user_model
):
    bob = django_user_model.objects.create_user(
        email="rm-conversations@x.com", password="StrongPass123!"
    )
    membership = OrganizationUser.objects.create(user=bob, org=acme, role=role_member)
    OrganizationUser.objects.create(user=bob, org=beta, role=role_member)
    acme_conversation = _conversation(bob, acme)
    binned_acme_conversation = _conversation(bob, acme, active=False, soft_deleted_at=timezone.now())
    beta_conversation = _conversation(bob, beta)
    colleague_conversation = _conversation(admin_acme, acme)

    svc.remove_member(actor=admin_acme, membership_id=membership.id)

    remaining = set(FlowAssistantConversation.all_objects.values_list("pk", flat=True))
    assert acme_conversation.pk not in remaining
    assert binned_acme_conversation.pk not in remaining
    assert {beta_conversation.pk, colleague_conversation.pk} <= remaining



@pytest.mark.django_db
def test_remove_last_admin_is_allowed_no_guard(admin_acme, acme, superadmin):
    # admin_acme is the only Org Admin of acme; a superadmin can remove them
    # (no last-org-admin guard — superadmin is the rescue backstop).
    own = OrganizationUser.objects.get(user=admin_acme, org=acme)
    svc.remove_member(actor=superadmin, membership_id=own.id)
    assert not OrganizationUser.objects.filter(pk=own.id).exists()


# ---- assignable users ----


@pytest.mark.django_db
def test_assignable_users_org_ids_limited_to_readable(
    client_as, admin_acme, acme, beta, role_member, django_user_model
):
    """A candidate in both Acme and Beta exposes only Acme to an Acme admin."""
    user = django_user_model.objects.create_user(
        email="both@x.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=role_member)
    OrganizationUser.objects.create(user=user, org=beta, role=role_member)

    rows = client_as(admin_acme).get("/api/admin/memberships/assignable-users/").json()["results"]

    assert [row["org_ids"] for row in rows if row["email"] == "both@x.com"] == [[acme.id]]


@pytest.mark.django_db
def test_assignable_users_no_duplicate_rows_for_multi_org_member(
    admin_acme, acme, beta, role_member, role_org_admin, django_user_model
):
    """The membership join is multi-valued; a user in two readable orgs must
    still appear once."""
    OrganizationUser.objects.create(user=admin_acme, org=beta, role=role_org_admin)
    user = django_user_model.objects.create_user(
        email="dup@x.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=role_member)
    OrganizationUser.objects.create(user=user, org=beta, role=role_member)

    rows = svc.list_assignable_users(actor=admin_acme)
    assert rows.filter(email="dup@x.com").count() == 1
