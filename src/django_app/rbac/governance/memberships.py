from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import Prefetch, Q
from django.db.models.functions import Lower
from loguru import logger
from rest_framework.exceptions import PermissionDenied
from src.shared.models import UserAction
from user_audit.context import mark_request_handled
from user_audit.recorder import record_user_action
from user_audit.targets import TargetDescription

from rbac.access.asserts import assert_within_ceiling
from rbac.access.effective import EffectivePermissions
from rbac.exceptions import (
    MembershipAlreadyExistsError,
    MembershipNotFoundError,
    OrganizationNotFoundError,
    OrgMembershipRequiredError,
    RoleNotFoundError,
    SelfMembershipModificationError,
    UserNotFoundError,
)
from rbac.governance.authorship import (
    AuthorshipReleaseService,
    SnapshotAuthorshipScrubService,
)
from rbac.governance.cross_org_base import CrossOrgResourceService
from rbac.governance.guards import UserManagementGuards
from rbac.governance.role_assignment_checks import assert_role_assignment_allowed
from rbac.models import ApiKey, Organization, OrganizationUser, Role
from rbac.models.enums import Permission, ResourceType
from rbac.signals import member_removed


def _member_description(membership, user) -> TargetDescription:
    # A membership has no name of its own; a reader knows it by the member's email.
    return TargetDescription(type="member", id=str(membership.pk), name=user.email)


class MembershipManagementService(CrossOrgResourceService):
    """Cross-org membership management (add / change-role / remove), gated by
    the MEMBERSHIPS permission per org. Extends the cross-org skeleton: the
    coarse door gate runs in the view; the precise per-org checks run here.

    Account creation is NOT here — it stays a superadmin-only operation on
    /api/admin/users/. `add_member` only LINKS an existing account.

    Invariants:
      - Escalation ceiling on assignment — a role may only be assigned if every
        grantable bit it carries is within the caller's own permissions in that
        org. Applied identically to built-in and custom roles: holding
        MEMBERSHIPS does not let you hand out authority you lack. Superadmin
        bypasses. `assert_role_is_assignable` still runs first and blocks the
        global Superadmin role and foreign-org custom roles.
      - The ceiling checks only the NEW role being assigned, never the target's
        CURRENT role — by design, since this model is permission-based, not
        hierarchy-based. There is no "you can't touch someone more privileged
        than you": a holder of MEMBERSHIPS.UPDATE/DELETE can change or remove
        any member's membership, Org Admins included. `remove_member` grants
        nothing new, so it has no ceiling check at all. Built-in roles are
        ordinary roles; the only thing that sets them apart is `is_built_in`
        (immutable role definition), which is unrelated to this ceiling.
      - A non-superadmin cannot change or remove their OWN membership.
      - No last-org-admin guard — superadmin is the rescue backstop.
    """

    rbac_resource_type = ResourceType.MEMBERSHIPS
    not_found_exception = MembershipNotFoundError

    def assert_can(self, effective, action) -> None:
        """Verb-gate override with a membership-specific message (the base
        raises a generic one)."""
        if not effective.can(self.rbac_resource_type.value, action):
            raise PermissionDenied(
                "You do not have permission to manage memberships in this organization."
            )

    # ---- read ----

    def list_memberships(
        self, actor, org_ids, search=None, role_id=None, status_value=None, scopes=None
    ):
        """Cross-org membership rows the actor may READ. Filtering by
        `search` (email/display_name), `role_id`, and `status`
        (active/inactive account). Ordering is applied by the view."""
        base_qs = OrganizationUser.objects.select_related("user", "org", "role")
        qs = self.apply_org_scope(
            actor=actor,
            org_ids=org_ids,
            base_qs=base_qs,
            org_field="org_id",
            scopes=scopes,
        )
        if search:
            qs = qs.filter(
                Q(user__email__icontains=search) | Q(user__display_name__icontains=search)
            )
        if role_id is not None:
            qs = qs.filter(role_id=role_id)
        if status_value == "active":
            qs = qs.filter(user__is_active=True)
        elif status_value == "inactive":
            qs = qs.filter(user__is_active=False)
        return qs

    def list_assignable_users(self, actor, search=None, scopes=None, org_ids=None):
        """Accounts the actor may attach to an organization: active,
        non-superadmin users already visible to them through an org where they
        can read members. A superadmin sees every active non-superadmin account,
        including ones that belong to no organization yet.

        Each row carries `_visible_memberships` — the user's memberships limited
        to the actor's readable orgs — so the serializer can report where they
        already belong without widening what the actor can see.

        `Lower("email")` is annotated rather than used directly in `order_by`
        because the queryset is DISTINCT, and Postgres requires every ORDER BY
        expression to appear in the select list.

        `org_ids` narrows the readable orgs like a list's `?org_ids=` (a
        forbidden id is a 403), so even a superadmin then sees only their members.
        """
        UserModel = get_user_model()  # noqa: N806    # noqa: N806
        readable = self._narrow_to_requested(
            readable=self.resolve_readable_org_ids(actor, scopes=scopes), org_ids=org_ids
        )

        visible_memberships = OrganizationUser.objects.select_related("org")
        if readable is not None:
            visible_memberships = visible_memberships.filter(org_id__in=readable)

        qs = UserModel.objects.filter(is_active=True, is_superadmin=False)
        if readable is not None:
            qs = qs.filter(organization_memberships__org_id__in=readable)
        if search:
            qs = qs.filter(Q(email__icontains=search) | Q(display_name__icontains=search))
        return (
            qs.prefetch_related(
                Prefetch(
                    "organization_memberships",
                    queryset=visible_memberships,
                    to_attr="_visible_memberships",
                )
            )
            .annotate(email_sort=Lower("email"))
            .order_by("email_sort", "id")
            .distinct()
        )

    # ---- create (link an existing user) ----

    @transaction.atomic
    def add_member(self, actor, org_id, email, user_id, role_id):
        """Link an existing user to `org_id` with `role_id`.

        By design, the target may be any active, non-superadmin account on the
        deployment, named by email or by `user_id`. It does not have to be in
        the caller's `list_assignable_users` scope, and the person is not asked
        to consent. Holding MEMBERSHIPS.CREATE in the org is the whole trust
        boundary: the org and permission checks run before the user lookup, so
        only such a holder can probe. Accepted consequences: the caller then
        sees the member's email and display name, and the distinct error codes
        reveal whether an email or id is an account, and whether that account
        is a superadmin or deactivated. See docs/rbac/user_management.md.

        Raises:
            OrganizationNotFoundError (404): the caller cannot see `org_id`.
            PermissionDenied (403): no MEMBERSHIPS.CREATE in `org_id`.
            UserNotFoundError (404): unknown email/user_id.
            SuperadminNotAssignableError (400): the target is a superadmin.
            InactiveUserError (400): the target account is deactivated.
            RoleNotFoundError (404): unknown `role_id`.
            InvalidRoleAssignmentError (400): Superadmin role or another org's role.
            PermissionEscalationError (403): the role exceeds the caller's own
                permissions.
            MembershipAlreadyExistsError (400): already a member.
        """
        effective = self._resolve_org_for_add(actor, org_id)
        self.assert_can(effective, Permission.CREATE)
        if not Organization.objects.filter(pk=org_id).exists():
            raise OrganizationNotFoundError()
        target = self._resolve_target_user(email=email, user_id=user_id)
        UserManagementGuards.assert_user_is_assignable_member(target)
        role = self._resolve_role(role_id)
        UserManagementGuards.assert_role_is_assignable(role, org_id=org_id)
        assert_within_ceiling(effective, EffectivePermissions.bits_of(role))
        assert_role_assignment_allowed(effective=effective, role=role, org_id=org_id)
        if OrganizationUser.objects.filter(user=target, org_id=org_id).exists():
            raise MembershipAlreadyExistsError()
        try:
            membership = OrganizationUser.objects.create(user=target, org_id=org_id, role=role)
        except IntegrityError as exc:
            # Pre-check above covers the common duplicate; reaching here means a
            # concurrent insert of the same (user, org) — still a duplicate.
            raise MembershipAlreadyExistsError() from exc
        logger.info(
            "MembershipManagementService.add_member actor={a} user={u} org={o} role={r}",
            a=getattr(actor, "email", "system"),
            u=target.email,
            o=org_id,
            r=role.name,
        )
        record_user_action(
            action=UserAction.CREATED,
            org_id=org_id,
            target_description=_member_description(membership, target),
        )
        return self._refetch(membership.pk)

    # ---- update role ----

    @transaction.atomic
    def change_role(self, actor, membership_id, role_id):
        """Change a member's role.

        A membership the caller cannot see → 404 (no-leak): an org they are
        not a member of, or one where they hold neither MEMBERSHIPS.READ nor
        MEMBERSHIPS.UPDATE. Own membership → 403 (self-mutation blocked). A
        visible membership whose org grants READ but not UPDATE → 403."""
        membership = self._get_membership_locked(membership_id)
        effective = self.resolve_for_write(
            actor, membership.org_id, action=Permission.UPDATE
        )  # no-leak 404
        self._assert_not_self(actor, membership)
        self.assert_can(effective, Permission.UPDATE)
        UserManagementGuards.assert_membership_holder_is_assignable(membership)
        new_role = self._resolve_role(role_id)
        UserManagementGuards.assert_role_is_assignable(new_role, org_id=membership.org_id)
        assert_within_ceiling(effective, EffectivePermissions.bits_of(new_role))
        assert_role_assignment_allowed(effective=effective, role=new_role, org_id=membership.org_id)
        previous_role_name = membership.role.name
        role_changed = membership.role_id != new_role.pk
        if role_changed:
            membership.role = new_role
            membership.save(update_fields=["role"])
        logger.info(
            "MembershipManagementService.change_role actor={a} membership={m} role={r}",
            a=getattr(actor, "email", "system"),
            m=membership_id,
            r=new_role.name,
        )
        if role_changed:
            record_user_action(
                action=UserAction.UPDATED,
                org_id=membership.org_id,
                target_description=_member_description(membership, membership.user),
                previous_name=previous_role_name,
            )
        else:
            mark_request_handled()
        return self._refetch(membership.pk)

    # ---- delete ----

    @transaction.atomic
    def remove_member(self, actor, membership_id):
        """Remove a membership, clear the user's authorship in that org and delete
        their API keys bound to it.

        Clears the user as author and last editor of the org's resources and of the
        flow version snapshots recorded in it, in the same transaction. Their keys in
        other orgs are untouched.

        A membership the caller cannot see → 404 (no-leak; see change_role);
        own → 403; visible but lacking MEMBERSHIPS.DELETE → 403. No
        last-org-admin guard by design."""
        membership = self._get_membership_locked(membership_id)
        effective = self.resolve_for_write(
            actor, membership.org_id, action=Permission.DELETE
        )  # no-leak 404
        self._assert_not_self(actor, membership)
        self.assert_can(effective, Permission.DELETE)
        removed_member = _member_description(membership, membership.user)
        membership.delete()
        released = AuthorshipReleaseService().release(
            user_id=membership.user_id, org_id=membership.org_id
        )
        scrubbed_snapshots = SnapshotAuthorshipScrubService().scrub_in_organization(
            user_id=membership.user_id, org_id=membership.org_id
        )
        deleted_api_keys, _ = ApiKey.objects.filter(
            created_by_id=membership.user_id, org_id=membership.org_id
        ).delete()
        member_removed.send(
            sender=OrganizationUser, user_id=membership.user_id, org_id=membership.org_id
        )
        logger.info(
            "MembershipManagementService.remove_member actor={a} membership={m} "
            "released_authorship={r} scrubbed_snapshots={v} deleted_api_keys={k}",
            a=getattr(actor, "email", "system"),
            m=membership_id,
            r=released,
            v=scrubbed_snapshots,
            k=deleted_api_keys,
        )
        record_user_action(
            action=UserAction.DELETED,
            org_id=membership.org_id,
            target_description=removed_member,
        )

    # ---- internals ----

    def _resolve_org_for_add(self, actor, org_id):
        """Precise per-org check for add — org comes from the body, not a
        row. A caller who is not a member of org_id (and not superadmin)
        cannot see it → OrganizationNotFoundError (404, no existence leak)."""
        try:
            return self._resolver.resolve(user=actor, org_id=org_id)
        except OrgMembershipRequiredError as exc:
            raise OrganizationNotFoundError() from exc

    @staticmethod
    def _get_membership_locked(membership_id):
        membership = (
            OrganizationUser.objects.select_for_update(of=["self"])
            .select_related("org", "role", "user")
            .filter(pk=membership_id)
            .first()
        )
        if membership is None:
            raise MembershipNotFoundError()
        return membership

    @staticmethod
    def _assert_not_self(actor, membership):
        if getattr(actor, "is_superadmin", False):
            return
        if getattr(actor, "id", None) == membership.user_id:
            raise SelfMembershipModificationError()

    @staticmethod
    def _resolve_target_user(email, user_id):
        # Deployment-wide lookup on purpose: `add_member` may link any account
        # (see its docstring), so this is not scoped to the caller's orgs.
        UserModel = get_user_model()  # noqa: N806
        if user_id is not None:
            user = UserModel.objects.filter(pk=user_id).first()
        else:
            user = UserModel.objects.filter(email__iexact=email).first()
        if user is None:
            raise UserNotFoundError()
        return user

    @staticmethod
    def _resolve_role(role_id):
        """Fetch the target role with its permission rows prefetched — the
        assignment ceiling reads them via `EffectivePermissions.bits_of`."""
        role = Role.objects.prefetch_related("permissions_set").filter(pk=role_id).first()
        if role is None:
            raise RoleNotFoundError()
        return role

    @staticmethod
    def _refetch(membership_pk):
        return OrganizationUser.objects.select_related("user", "org", "role").get(pk=membership_pk)
