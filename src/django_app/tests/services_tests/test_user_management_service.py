"""UserManagementService: what revoking superadmin and deleting a user remove, keep and
roll back. Gates, wrong phrases and the simple flag flips are pinned over HTTP in
tests/api_tests/test_rbac_user_management.py and tests/api_tests/test_delete_users.py."""


import uuid

import pytest
from django.contrib.auth import get_user_model

from tables.graph_versioning.services import GraphVersioningService
from tables.models.graph_models import Graph, GraphNote, GraphVersion
from tables.models.flow_assistant_models import FlowAssistant, FlowAssistantConversation
from rbac.models import ApiKey, Organization, OrganizationUser, Role
from rbac.models.enums import BuiltInRole
from rbac.exceptions import LastSuperadminError, UserNotFoundError
from rbac.governance.users import UserManagementService


@pytest.fixture
def service():
    return UserManagementService()


@pytest.fixture
def active_superadmin(db, django_user_model):
    """One active superadmin -- the system minimum."""
    return django_user_model.objects.create_user(
        email="sa-seq@example.com",
        password="StrongPass123!",
        is_superadmin=True,
        is_active=True,
    )


@pytest.fixture
def second_active_superadmin(db, django_user_model):
    """A second active superadmin to allow demotion of the first."""
    return django_user_model.objects.create_user(
        email="sa-seq-2@example.com",
        password="StrongPass123!",
        is_superadmin=True,
        is_active=True,
    )


@pytest.fixture
def inactive_superadmin(db, django_user_model):
    """A superadmin whose account is deactivated (is_superadmin=True, is_active=False).

    Does NOT count toward the active-superadmin quorum.
    """
    return django_user_model.objects.create_user(
        email="sa-inactive-seq@example.com",
        password="StrongPass123!",
        is_superadmin=True,
        is_active=False,
    )


@pytest.mark.django_db
def test_revoke_inactive_superadmin_flips_flag(
    service, active_superadmin, inactive_superadmin
):
    """Revoking an inactive superadmin (is_superadmin=True, is_active=False)
    goes through the else-branch: the target is not in superadmins_map because
    that map only contains is_active=True rows. The guard is not triggered.
    The method still sets is_superadmin=False.

    Precondition: there is at least one active superadmin so the active quorum
    is non-zero, but the target is inactive -- it must not count toward the
    quorum check.
    """
    result = service.revoke_superadmin(
        actor=None, target_user_id=inactive_superadmin.pk
    )

    assert result.pk == inactive_superadmin.pk
    assert result.is_superadmin is False

    inactive_superadmin.refresh_from_db()
    assert inactive_superadmin.is_superadmin is False


# ---------------------------------------------------------------------------
# delete_user
#
# build_affected_resources unit tests live in test_delete_collector.py --
# it's shared with OrganizationManagementService, not specific to this
# service.
# ---------------------------------------------------------------------------


@pytest.fixture
def actor(db, django_user_model):
    user = django_user_model.objects.create_user(
        email="actor@x.com", password="StrongPass123!"
    )
    user.is_superadmin = True
    user.save(update_fields=["is_superadmin"])
    return user


@pytest.fixture
def target_user(db, django_user_model):
    return django_user_model.objects.create_user(
        email="target@x.com", password="StrongPass123!"
    )


@pytest.mark.django_db
def test_delete_user_preview_reports_memberships_and_api_keys(actor, target_user, issue_api_key):
    role = Role.objects.get(name=BuiltInRole.MEMBER, is_built_in=True, org__isnull=True)
    first_org = Organization.objects.create(name="Preview Membership Org One")
    second_org = Organization.objects.create(name="Preview Membership Org Two")
    OrganizationUser.objects.create(user=target_user, org=first_org, role=role)
    OrganizationUser.objects.create(user=target_user, org=second_org, role=role)
    issue_api_key(user=target_user, name="preview-key")

    preview = UserManagementService().preview_delete(
        actor=actor, target_user_id=target_user.pk
    )

    assert preview.affected_resources["memberships"] == 2
    assert preview.affected_resources["api_keys"] == 1


@pytest.mark.django_db
def test_delete_user_dry_run_prediction_matches_what_the_delete_actually_removes(
    actor, target_user, issue_api_key, settings, tmp_path
):
    """The load-bearing guarantee: the delete removes exactly the rows the preview predicted, and nothing else."""
    from django.core.files.uploadedfile import SimpleUploadedFile

    org = Organization.objects.create(name="Cross-check Membership Org")
    role = Role.objects.get(name=BuiltInRole.MEMBER, is_built_in=True, org__isnull=True)
    OrganizationUser.objects.create(user=target_user, org=org, role=role)
    issue_api_key(user=target_user, name="cross-check-key")
    settings.MEDIA_ROOT = str(tmp_path)
    target_user.avatar.save(
        "face.png", SimpleUploadedFile("face.png", b"fake-image-bytes"), save=True
    )

    service = UserManagementService()
    preview = service.preview_delete(actor=actor, target_user_id=target_user.pk)
    actual = service.delete_user(
        actor=actor,
        target_user_id=target_user.pk,
        verification_phrase=f"delete-{target_user.email}",
    )

    assert preview.affected_resources == actual.affected_resources


@pytest.mark.django_db
@pytest.mark.parametrize("target_is_superadmin", [False, True], ids=["member", "superadmin"])
def test_deleting_a_user_scrubs_them_from_version_snapshots_of_every_org(
    actor, target_user, django_user_model, target_is_superadmin
):
    """A superadmin holds no memberships yet may author flows in any organization."""
    role = Role.objects.get(name=BuiltInRole.MEMBER, is_built_in=True, org__isnull=True)
    member_org = Organization.objects.create(name="Scrub Member Org")
    other_org = Organization.objects.create(name="Scrub Other Org")
    if target_is_superadmin:
        target_user.is_superadmin = True
        target_user.save(update_fields=["is_superadmin"])
    else:
        OrganizationUser.objects.create(user=target_user, org=member_org, role=role)
    colleague = django_user_model.objects.create_user(
        email="scrub-colleague@x.com", password="StrongPass123!"
    )
    member_flow = Graph.objects.create(name="member-flow", org=member_org)
    GraphNote.objects.create(graph=member_flow, content="note", created_by=target_user)
    other_flow = Graph.objects.create(name="other-flow", org=other_org)
    GraphNote.objects.create(graph=other_flow, content="note", created_by=target_user)
    colleague_flow = Graph.objects.create(name="colleague-flow", org=other_org)
    GraphNote.objects.create(graph=colleague_flow, content="note", created_by=colleague)
    versioning_service = GraphVersioningService()
    member_version = versioning_service.save_version(member_flow, name="member-v1")
    other_version = versioning_service.save_version(other_flow, name="other-v1")
    colleague_version = versioning_service.save_version(colleague_flow, name="colleague-v1")

    UserManagementService().delete_user(
        actor=actor,
        target_user_id=target_user.pk,
        verification_phrase=f"delete-{target_user.email}",
    )

    assert _recorded_node_authors(member_version) == {None}
    assert _recorded_node_authors(other_version) == {None}
    assert _recorded_node_authors(colleague_version) == {colleague.id}


def _recorded_node_authors(version) -> set[int | None]:
    snapshot = GraphVersion.objects.get(pk=version.pk).snapshot
    return {entry["created_by"] for entry in snapshot["node_authorship"].values()}


@pytest.mark.django_db
def test_delete_user_refused_by_the_locked_last_superadmin_recheck_rolls_back_the_scrub(
    actor, target_user, monkeypatch
):
    """The scrub runs before the locked re-check; a refusal there must undo it."""
    target_user.is_superadmin = True
    target_user.save(update_fields=["is_superadmin"])
    get_user_model().objects.filter(pk=actor.pk).update(is_superadmin=False)
    flow = Graph.objects.create(
        name="last-superadmin-flow", org=Organization.objects.create(name="Scrub Rollback Org")
    )
    GraphNote.objects.create(graph=flow, content="note", created_by=target_user)
    version = GraphVersioningService().save_version(flow, name="v1")
    # Lets the call past the unlocked pre-check, as when a concurrent demotion lands
    # between that check and the locked one.
    monkeypatch.setattr(
        UserManagementService, "_assert_deletable_user", staticmethod(lambda actor, instance: None)
    )

    with pytest.raises(LastSuperadminError):
        UserManagementService().delete_user(
            actor=actor,
            target_user_id=target_user.pk,
            verification_phrase=f"delete-{target_user.email}",
        )

    assert _recorded_node_authors(version) == {target_user.pk}


@pytest.mark.django_db
def test_deleting_a_user_removes_their_memberships(actor, target_user):
    org = Organization.objects.create(name="Membership Org")
    role = Role.objects.get(name=BuiltInRole.MEMBER, is_built_in=True, org__isnull=True)
    OrganizationUser.objects.create(user=target_user, org=org, role=role)

    UserManagementService().delete_user(
        actor=actor,
        target_user_id=target_user.pk,
        verification_phrase=f"delete-{target_user.email}",
    )

    assert not OrganizationUser.objects.filter(org=org).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("dry_run", [True, False], ids=["preview", "delete"])
def test_the_last_superadmin_is_refused_with_a_400_and_kept(django_user_model, actor, dry_run):
    victim = django_user_model.objects.create_user(
        email="last-superadmin@x.com", password="StrongPass123!", is_superadmin=True
    )
    # `actor` is the only OTHER superadmin; demote it so the victim is the last one.
    django_user_model.objects.filter(pk=actor.pk).update(is_superadmin=False)
    service = UserManagementService()

    with pytest.raises(LastSuperadminError) as raised:
        if dry_run:
            service.preview_delete(actor=actor, target_user_id=victim.pk)
        else:
            service.delete_user(
                actor=actor, target_user_id=victim.pk, verification_phrase=f"delete-{victim.email}"
            )

    assert raised.value.status_code == 400
    assert django_user_model.objects.filter(pk=victim.pk).exists()


@pytest.mark.django_db
def test_deleting_a_user_blacklists_their_refresh_tokens(actor, target_user):
    from rest_framework_simplejwt.token_blacklist.models import (
        BlacklistedToken,
        OutstandingToken,
    )
    from rest_framework_simplejwt.tokens import RefreshToken

    RefreshToken.for_user(target_user)
    token_ids = list(
        OutstandingToken.objects.filter(user=target_user).values_list("id", flat=True)
    )
    assert token_ids, "fixture failed to mint an outstanding token"

    UserManagementService().delete_user(
        actor=actor,
        target_user_id=target_user.pk,
        verification_phrase=f"delete-{target_user.email}",
    )

    assert BlacklistedToken.objects.filter(token_id__in=token_ids).count() == len(token_ids)


@pytest.mark.django_db
def test_user_avatar_is_previewed_and_removed_from_disk(
    actor, target_user, settings, tmp_path, django_capture_on_commit_callbacks
):
    """The avatar lives on local disk, not in MinIO: the report names it and the real delete removes the file."""
    from pathlib import Path

    from django.core.files.uploadedfile import SimpleUploadedFile

    settings.MEDIA_ROOT = str(tmp_path)
    target_user.avatar.save(
        "face.png", SimpleUploadedFile("face.png", b"fake-image-bytes"), save=True
    )
    avatar_name = target_user.avatar.name
    stored = Path(settings.MEDIA_ROOT) / avatar_name
    assert stored.exists(), "fixture failed to write the avatar"

    service = UserManagementService()
    preview = service.preview_delete(actor=actor, target_user_id=target_user.pk)
    assert preview.affected_resources["avatar"] == 1
    assert stored.exists(), "a dry run must not touch the file"

    with django_capture_on_commit_callbacks(execute=True):
        service.delete_user(
            actor=actor,
            target_user_id=target_user.pk,
            verification_phrase=f"delete-{target_user.email}",
        )

    assert not stored.exists()


@pytest.mark.django_db
def test_avatar_cleanup_failure_does_not_undo_a_committed_delete(
    actor, target_user, django_user_model, settings, tmp_path, mocker, django_capture_on_commit_callbacks
):
    """A storage failure while deleting the orphaned avatar is logged, never re-raised, and never undoes the already-committed delete."""
    from django.core.files.uploadedfile import SimpleUploadedFile

    settings.MEDIA_ROOT = str(tmp_path)
    target_user.avatar.save(
        "face.png", SimpleUploadedFile("face.png", b"fake-image-bytes"), save=True
    )
    mocker.patch.object(
        target_user.avatar.storage, "delete", side_effect=RuntimeError("storage unavailable")
    )

    with django_capture_on_commit_callbacks(execute=True):
        UserManagementService().delete_user(
            actor=actor,
            target_user_id=target_user.pk,
            verification_phrase=f"delete-{target_user.email}",
        )

    assert not django_user_model.objects.filter(pk=target_user.pk).exists()


@pytest.mark.django_db(transaction=True)
def test_files_are_only_removed_once_the_delete_commits(
    actor, target_user, django_user_model, settings, tmp_path
):
    """If the caller's transaction rolls back, the user is back and so must their avatar be."""
    from pathlib import Path

    from django.core.files.uploadedfile import SimpleUploadedFile
    from django.db import transaction

    settings.MEDIA_ROOT = str(tmp_path)
    target_user.avatar.save("face.png", SimpleUploadedFile("face.png", b"fake-image-bytes"), save=True)
    stored = Path(settings.MEDIA_ROOT) / target_user.avatar.name

    with pytest.raises(RuntimeError):
        with transaction.atomic():
            UserManagementService().delete_user(
                actor=actor, target_user_id=target_user.pk, verification_phrase=f"delete-{target_user.email}"
            )
            raise RuntimeError("the caller's transaction fails after the delete")

    assert django_user_model.objects.filter(pk=target_user.pk).exists()
    assert stored.exists()


@pytest.mark.django_db
def test_deleting_an_unknown_user_is_not_found(actor):
    with pytest.raises(UserNotFoundError):
        UserManagementService().delete_user(
            actor=actor, target_user_id=999_999, verification_phrase=None
        )


# ---- superadmin revocation releases authorship ----


@pytest.fixture
def authorship_orgs(db):
    return (
        Organization.objects.create(name="Authorship-Org-A"),
        Organization.objects.create(name="Authorship-Org-B"),
    )


@pytest.mark.django_db
def test_revoke_after_promotion_releases_authorship_in_every_org(
    service, active_superadmin, authorship_orgs, django_user_model
):
    org_a, org_b = authorship_orgs
    member_role = Role.objects.get(name=BuiltInRole.MEMBER, is_built_in=True, org__isnull=True)
    promoted = django_user_model.objects.create_user(
        email="promoted-author@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=promoted, org=org_a, role=member_role)
    OrganizationUser.objects.create(user=promoted, org=org_b, role=member_role)
    flow_a = Graph.objects.create(name="promoted-flow-a", org=org_a, created_by=promoted)
    flow_b = Graph.objects.create(name="promoted-flow-b", org=org_b, created_by=promoted)
    note_b = GraphNote.objects.create(graph=flow_b, content="promoted", created_by=promoted)

    service.grant_superadmin(actor=active_superadmin, target_user_id=promoted.pk)
    flow_a.refresh_from_db()
    note_b.refresh_from_db()
    assert flow_a.created_by_id == promoted.pk
    assert note_b.created_by_id == promoted.pk

    service.revoke_superadmin(actor=active_superadmin, target_user_id=promoted.pk)

    flow_a.refresh_from_db()
    flow_b.refresh_from_db()
    note_b.refresh_from_db()
    assert flow_a.created_by_id is None
    assert flow_b.created_by_id is None
    assert note_b.created_by_id is None


@pytest.mark.django_db
def test_promotion_keeps_api_keys_although_memberships_are_purged(
    service, active_superadmin, authorship_orgs, django_user_model, issue_api_key
):
    org_a, _ = authorship_orgs
    member_role = Role.objects.get(name=BuiltInRole.MEMBER, is_built_in=True, org__isnull=True)
    promoted = django_user_model.objects.create_user(
        email="promoted-key-owner@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=promoted, org=org_a, role=member_role)
    _, key = issue_api_key(user=promoted, org=org_a)

    service.grant_superadmin(actor=active_superadmin, target_user_id=promoted.pk)

    assert not OrganizationUser.objects.filter(user=promoted).exists()
    assert ApiKey.objects.filter(pk=key.pk, org=org_a).exists()


@pytest.mark.django_db
def test_revoke_after_promotion_deletes_the_keys_the_user_can_no_longer_use(
    service, active_superadmin, authorship_orgs, django_user_model, issue_api_key
):
    org_a, org_b = authorship_orgs
    member_role = Role.objects.get(name=BuiltInRole.MEMBER, is_built_in=True, org__isnull=True)
    promoted = django_user_model.objects.create_user(
        email="promoted-then-revoked@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=promoted, org=org_a, role=member_role)
    _, member_key = issue_api_key(user=promoted, org=org_a)
    service.grant_superadmin(actor=active_superadmin, target_user_id=promoted.pk)
    _, superadmin_key = issue_api_key(user=promoted, org=org_b)

    service.revoke_superadmin(actor=active_superadmin, target_user_id=promoted.pk)

    assert not ApiKey.objects.filter(pk__in=[member_key.pk, superadmin_key.pk]).exists()


@pytest.mark.django_db
def test_revoke_keeps_keys_where_membership_remains_and_other_users_keys(
    service, active_superadmin, second_active_superadmin, authorship_orgs, issue_api_key
):
    org_a, org_b = authorship_orgs
    member_role = Role.objects.get(name=BuiltInRole.MEMBER, is_built_in=True, org__isnull=True)
    OrganizationUser.objects.create(user=second_active_superadmin, org=org_a, role=member_role)
    _, kept_key = issue_api_key(user=second_active_superadmin, org=org_a)
    _, deleted_key = issue_api_key(user=second_active_superadmin, org=org_b)
    _, bystander_key = issue_api_key(user=active_superadmin, org=org_b)

    service.revoke_superadmin(
        actor=active_superadmin, target_user_id=second_active_superadmin.pk
    )

    remaining = set(ApiKey.objects.values_list("pk", flat=True))
    assert {kept_key.pk, bystander_key.pk} <= remaining
    assert deleted_key.pk not in remaining


def _conversation(user, org):
    graph = Graph.objects.create(name=f"assistant-flow-{uuid.uuid4()}", org=org)
    return FlowAssistantConversation.objects.create(
        flow_assistant=FlowAssistant.objects.create(graph=graph), user=user
    )


@pytest.mark.django_db
def test_promotion_keeps_assistant_conversations_although_memberships_are_purged(
    service, active_superadmin, authorship_orgs, django_user_model
):
    org_a, _ = authorship_orgs
    member_role = Role.objects.get(name=BuiltInRole.MEMBER, is_built_in=True, org__isnull=True)
    promoted = django_user_model.objects.create_user(
        email="promoted-conversation-owner@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=promoted, org=org_a, role=member_role)
    conversation = _conversation(promoted, org_a)

    service.grant_superadmin(actor=active_superadmin, target_user_id=promoted.pk)

    assert FlowAssistantConversation.objects.filter(pk=conversation.pk).exists()


@pytest.mark.django_db
def test_revoke_deletes_assistant_conversations_outside_remaining_memberships(
    service, active_superadmin, second_active_superadmin, authorship_orgs
):
    org_a, org_b = authorship_orgs
    member_role = Role.objects.get(name=BuiltInRole.MEMBER, is_built_in=True, org__isnull=True)
    OrganizationUser.objects.create(user=second_active_superadmin, org=org_a, role=member_role)
    kept = _conversation(second_active_superadmin, org_a)
    deleted = _conversation(second_active_superadmin, org_b)
    bystander = _conversation(active_superadmin, org_b)

    service.revoke_superadmin(
        actor=active_superadmin, target_user_id=second_active_superadmin.pk
    )

    remaining = set(FlowAssistantConversation.all_objects.values_list("pk", flat=True))
    assert {kept.pk, bystander.pk} <= remaining
    assert deleted.pk not in remaining


@pytest.mark.django_db
def test_revoke_keeps_authorship_where_membership_remains(
    service, active_superadmin, second_active_superadmin, authorship_orgs
):
    org_a, org_b = authorship_orgs
    member_role = Role.objects.get(name=BuiltInRole.MEMBER, is_built_in=True, org__isnull=True)
    # A superadmin created directly (first setup, create_superadmin) keeps the
    # memberships it was created with; they were never purged by a promotion.
    OrganizationUser.objects.create(user=second_active_superadmin, org=org_a, role=member_role)
    flow_a = Graph.objects.create(
        name="kept-flow-a", org=org_a, created_by=second_active_superadmin
    )
    flow_b = Graph.objects.create(
        name="released-flow-b", org=org_b, created_by=second_active_superadmin
    )

    note_a = GraphNote.objects.create(
        graph=flow_a, content="kept", created_by=second_active_superadmin
    )
    note_b = GraphNote.objects.create(
        graph=flow_b, content="released", created_by=second_active_superadmin
    )

    service.revoke_superadmin(
        actor=active_superadmin, target_user_id=second_active_superadmin.pk
    )

    flow_a.refresh_from_db()
    flow_b.refresh_from_db()
    note_a.refresh_from_db()
    note_b.refresh_from_db()
    assert flow_a.created_by_id == second_active_superadmin.pk
    assert note_a.created_by_id == second_active_superadmin.pk
    assert flow_b.created_by_id is None
    assert note_b.created_by_id is None


@pytest.mark.django_db
def test_revoke_of_non_superadmin_keeps_authorship(
    service, active_superadmin, authorship_orgs, django_user_model
):
    org_a, _ = authorship_orgs
    regular = django_user_model.objects.create_user(
        email="regular-author@example.com", password="StrongPass123!"
    )
    flow = Graph.objects.create(name="regular-flow", org=org_a, created_by=regular)

    service.revoke_superadmin(actor=active_superadmin, target_user_id=regular.pk)

    flow.refresh_from_db()
    assert flow.created_by_id == regular.pk
