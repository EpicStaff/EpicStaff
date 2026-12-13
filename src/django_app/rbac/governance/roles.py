"""RoleManagementService — read surface in this story; writes land
later (custom roles) with the BuiltInRoleImmutableError guard already
in place via `assert_mutable`.
"""

from collections import defaultdict

from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from rest_framework.exceptions import PermissionDenied
from src.shared.models import UserAction
from user_audit.context import mark_request_handled
from user_audit.recorder import record_user_action

from rbac.access.asserts import assert_within_ceiling
from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions.editor import (
    EntityRuleChange,
    RoleAccessChanges,
    RoleAccessChangeSummary,
    RolePermissionEditor,
)
from rbac.access.entity_permissions.registry import kind_for
from rbac.exceptions import (
    BuiltInRoleImmutableError,
    FormValidationError,
    OrganizationNotFoundError,
    OrgMembershipRequiredError,
    RoleNameConflictError,
    RoleNotFoundError,
    SelfRoleDeletionError,
)
from rbac.governance.cross_org_base import CrossOrgResourceService
from rbac.governance.guards import UserManagementGuards
from rbac.governance.role_assignment_checks import assert_role_assignment_allowed
from rbac.models import Organization, OrganizationUser, Role
from rbac.models.enums import BuiltInRole, Permission, ResourceType

# The keys of a partial update that change what the role may do.
_ACCESS_CHANGE_KEYS = frozenset(
    {
        "permissions",
        "auto_grant_new_entities",
        "entity_permission_changes",
        "give_actions_everywhere",
        "remove_actions_everywhere",
    }
)


def _built_in_role_needs_org_id() -> FormValidationError:
    return FormValidationError(
        [
            {
                "field": "org_id",
                "value": None,
                "reason": "Required for a built-in role, which belongs to no organization.",
            }
        ]
    )


class RoleManagementService(CrossOrgResourceService):
    rbac_resource_type = ResourceType.ROLES
    not_found_exception = RoleNotFoundError

    _access_editor = RolePermissionEditor()

    def assert_mutable(self, role: Role) -> None:
        """Future write methods call this before update/delete. Shipped
        now so the rule 'edit/delete a built-in role is rejected' is
        satisfied immediately."""
        if role.is_built_in:
            raise BuiltInRoleImmutableError()

    @staticmethod
    def _attach_assigned_counts(roles, org_id: int | None) -> None:
        role_ids = [r.id for r in roles]
        if not role_ids:
            return
        filters = {"role_id__in": role_ids}
        if org_id is not None:
            filters["org_id"] = org_id
        counts_qs = (
            OrganizationUser.objects.filter(**filters).values("role_id").annotate(c=Count("id"))
        )
        counts = {row["role_id"]: row["c"] for row in counts_qs}
        for role in roles:
            role._assigned_count = counts.get(role.id, 0)

    # ---- writes ----

    def create_role(
        self,
        actor,
        org_id,
        name,
        description,
        permissions,
        auto_grant_new_entities=None,
        entity_permission_changes=(),
        give_actions_everywhere=(),
        remove_actions_everywhere=(),
        keep_existing_item_actions=None,
    ) -> Role:
        """Create an org-scoped custom role. `permissions` is a list of
        {resource_type, bitmask}; `auto_grant_new_entities`,
        `entity_permission_changes`, `give_actions_everywhere`,
        `remove_actions_everywhere` and `keep_existing_item_actions` are as
        `RoleValidationService` cleans them; the last changes nothing on a new
        role, which has no Default Actions to remove. Enforces per-org CREATE; the escalation ceiling is held by the
        editor, after its validation. Atomic.

        `permissions` are the new role's Default Actions: what it gets on new
        items. Like any save, they change no existing item, on which the new
        role held nothing, so it gets nothing there unless
        `give_actions_everywhere` gives it.

        Raises:
            FormValidationError: The role may not hold the access asked for
                (see `RolePermissionEditor.apply`); nothing is created.
            PermissionEscalationError: The access is valid but beyond the
                actor's own; nothing is created.
        """
        with transaction.atomic():
            role, effective = self._insert_custom_role(actor, org_id, name, description)
            access = self._access_editor.apply(
                role=role,
                changes=self._access_changes(
                    permissions,
                    auto_grant_new_entities,
                    entity_permission_changes,
                    give_actions_everywhere,
                    remove_actions_everywhere,
                    keep_existing_item_actions,
                ),
                actor=effective,
            )
            record_user_action(
                action=UserAction.CREATED, org_id=org_id, target=role, details=access.lines
            )
        return self._build_role_response(role_id=role.id)

    def duplicate_role(self, actor, role_id, org_id, name, description) -> Role:
        """Create a custom role holding the access of another role.

        The copy gets the source's Default Actions and new-items settings and, in the
        source's organization, every own rule (see `RolePermissionEditor.copy_access`).
        Needs ROLES READ on the source and ROLES CREATE in the target organization; the
        escalation ceiling holds the copy as a whole. Atomic: a refused copy leaves no
        role and no rule behind and records nothing.

        Args:
            org_id: The organization the copy goes to; None is the source's. Required
                for a built-in source, which belongs to none.

        Returns:
            The new role, prepared for `RoleDuplicateResponseSerializer`:
            `_entity_permissions_copied` says whether the own rules were copied.

        Raises:
            RoleNotFoundError: No such role, or one the actor cannot read.
            FormValidationError: A built-in source without `org_id`.
            RoleNameConflictError: The name is taken in the target organization.
            PermissionEscalationError: The copy holds more than the actor does.
        """
        with transaction.atomic():
            readable, _ = self._get_role_with_read_access(actor=actor, role_id=role_id)
            # Locked like a save locks it: a save running meanwhile cannot give the copy
            # a mix of its access before and after.
            source = self._get_locked_role(role_id=readable.pk)
            target_org_id = org_id if org_id is not None else source.org_id
            if target_org_id is None:
                raise _built_in_role_needs_org_id()
            role, effective = self._insert_custom_role(actor, target_org_id, name, description)
            copied = self._access_editor.copy_access(source=source, target=role, actor=effective)
            # Imported here: the plugins app depends on rbac, so a module-level import cycles.
            from plugins.access.role_permission_service import PluginRolePermissionService
            from plugins.audit import log_role_plugin_actions

            plugin_changes = PluginRolePermissionService().copy_role_permissions(
                actor, source, role, effective
            )
            record_user_action(
                action=UserAction.CREATED,
                org_id=target_org_id,
                target=role,
                details=[f'Copied from role "{source.name}"', *copied.lines],
            )
        for grant, before, after in plugin_changes:
            log_role_plugin_actions(
                actor,
                role_id=role.pk,
                org_id=role.org_id,
                identifier=grant.plugin.identifier,
                before=before,
                after=after,
            )
        response_role = self._build_role_response(role_id=role.id)
        response_role._entity_permissions_copied = copied.rules_copied
        return response_role

    def _insert_custom_role(
        self, actor, org_id, name, description
    ) -> tuple[Role, EffectivePermissions]:
        """Insert a custom role with no access yet, inside the caller's transaction.

        Returns the role and the actor's permissions in its organization.

        Raises:
            PermissionDenied: The actor may not create roles in the organization.
            RoleNameConflictError: The name is taken there.
            OrganizationNotFoundError: No such organization.
        """
        effective = self._resolver.resolve(user=actor, org_id=org_id)
        self.assert_can(effective=effective, action=Permission.CREATE)
        self._assert_name_available(org_id=org_id, name=name, exclude_role_id=None)
        # For non-superadmin callers the resolve() above already proved
        # membership (hence the org exists). Superadmin skips that check, so
        # guard here to turn a bad org_id into a 404 instead of an FK
        # IntegrityError (500).
        if not Organization.objects.filter(pk=org_id).exists():
            raise OrganizationNotFoundError()
        try:
            role = Role.objects.create(
                name=name, description=description, org_id=org_id, is_built_in=False
            )
        except IntegrityError as exc:
            raise RoleNameConflictError() from exc
        return role, effective

    def update_role(self, actor, role_id, changes) -> Role:
        """Apply a partial update (subset of name / description / permissions /
        auto_grant_new_entities / entity_permission_changes, as
        `RoleValidationService` cleans them). `permissions`, if present, is the
        whole of the Default Actions: a resource type it leaves out keeps its row
        with no actions. What it removes from a type with per-item rules is kept
        on, or removed from, the existing items as `keep_existing_item_actions`
        says (see `RoleAccessChanges`). Atomic + row-locked: a refused access change
        (FormValidationError, or PermissionEscalationError for access beyond the
        actor's own; see `RolePermissionEditor.apply`) leaves the name and
        description as they were too.

        A role the caller cannot see raises RoleNotFoundError (404) from
        `resolve_for_write`, so this endpoint never confirms an id that the
        detail route reports as missing; only a visible role can reach the
        403 from `assert_can`. Built-ins short-circuit before either check —
        they are visible to every caller, so their 403 leaks nothing."""
        with transaction.atomic():
            role, previous_name, summary = self._write_update(
                actor, role_id, changes, dry_run=False
            )
            self._record_update(role, previous_name=previous_name, summary=summary)
        return self._build_role_response(role_id=role.id)

    def preview_update(self, actor, role_id, changes) -> RoleAccessChangeSummary:
        """Run `update_role` and roll all of it back: say what the save would change.

        Checks, validates and refuses exactly like `update_role`, with the same
        errors. Stores nothing and records no user action. The summary also counts
        the items that would gain or lose each action; a number counts only the items
        the actor can view, the others are told as "some you can't see".

        Returns:
            The lines of `RolePermissionEditor.apply`; `changed` is also true for a
            new name or description alone, which add no line.
        """
        with transaction.atomic():
            role, previous_name, summary = self._write_update(actor, role_id, changes, dry_run=True)
            transaction.set_rollback(True)
        mark_request_handled()
        return RoleAccessChangeSummary(
            lines=summary.lines, changed=summary.changed or role.name != previous_name
        )

    def _write_update(
        self, actor, role_id, changes, *, dry_run: bool
    ) -> tuple[Role, str, RoleAccessChangeSummary]:
        """Write a partial update inside the caller's transaction.

        Returns the role, its name before, and what changed apart from the name:
        the access lines, and whether the access or the description changed.
        """
        role = self._get_locked_role(role_id=role_id)
        self.assert_mutable(role)
        effective = self.resolve_for_write(actor, role.org_id, action=Permission.UPDATE)
        self.assert_can(effective=effective, action=Permission.UPDATE)
        previous_name, previous_description = role.name, role.description
        if "name" in changes:
            self._assert_name_available(
                org_id=role.org_id, name=changes["name"], exclude_role_id=role.id
            )
            role.name = changes["name"]
        if "description" in changes:
            role.description = changes["description"]
        try:
            role.save(update_fields=["name", "description", "updated_at"])
        except IntegrityError as exc:
            raise RoleNameConflictError() from exc
        access = self._apply_access_changes(role, changes, actor=effective, dry_run=dry_run)
        other_change = access.changed or role.description != previous_description
        return (
            role,
            previous_name,
            RoleAccessChangeSummary(lines=access.lines, changed=other_change),
        )

    @staticmethod
    def _record_update(role: Role, *, previous_name: str, summary: RoleAccessChangeSummary) -> None:
        """Record a rename as renamed with the old name and any other change as updated, both
        when both changed, and nothing for an update that changed nothing. `summary` is what
        changed apart from the name; the updated record carries its lines, one per change."""
        if role.name != previous_name:
            record_user_action(
                action=UserAction.RENAMED,
                org_id=role.org_id,
                target=role,
                previous_name=previous_name,
            )
        if summary.changed:
            record_user_action(
                action=UserAction.UPDATED,
                org_id=role.org_id,
                target=role,
                details=summary.lines,
            )
        if role.name == previous_name and not summary.changed:
            mark_request_handled()

    def preview_delete(self, actor, role_id) -> dict:
        """Dry-run: report the memberships that a delete would reassign to
        Viewer. No mutation.

        Uses the same authorization as `delete_role` — membership in the
        role's org (404 otherwise, no existence leak), the DELETE verb and,
        for a role somebody holds, the assignment ceiling on the Viewer role —
        so the preview never disagrees with the real delete. Read-only, so
        the role is fetched without a row lock."""
        role = self._fetch_role_or_404(role_id=role_id)
        self.assert_mutable(role)
        effective = self.resolve_for_write(actor, role.org_id, action=Permission.DELETE)
        self.assert_can(effective=effective, action=Permission.DELETE)
        self._assert_not_own_role(actor=actor, role=role)
        self._assert_holders_may_land_on(
            self._landing_role_of_holders(), effective=effective, role=role
        )
        memberships = OrganizationUser.objects.filter(role_id=role.id).select_related("user")
        affected = [
            {
                "user_id": m.user_id,
                "email": m.user.email,
                "display_name": m.user.display_name,
            }
            for m in memberships
        ]
        return {
            "role_id": role.id,
            "assigned_count": len(affected),
            "affected_users": affected,
        }

    def delete_role(self, actor, role_id) -> int:
        """Reassign every member to the built-in Viewer role, then delete
        the role. Members are never evicted. Returns the reassigned count.
        Atomic + row-locked.

        Moving the holders is an assignment of the Viewer role by the actor,
        so it is held to the assignment ceiling. A role nobody holds is
        deleted without it.

        Raises:
            PermissionEscalationError: The role has holders and the Viewer
                role gives more than the actor holds; nothing is changed.
        """
        with transaction.atomic():
            role = self._get_locked_role(role_id=role_id, to_delete=True)
            self.assert_mutable(role)
            effective = self.resolve_for_write(actor, role.org_id, action=Permission.DELETE)
            self.assert_can(effective=effective, action=Permission.DELETE)
            self._assert_not_own_role(actor=actor, role=role)
            viewer_role = self._landing_role_of_holders()
            self._assert_holders_may_land_on(viewer_role, effective=effective, role=role)
            reassigned = OrganizationUser.objects.filter(role_id=role.id).update(
                role_id=viewer_role.id
            )
            # Recorded before the delete: a deleted instance has no pk left to describe.
            record_user_action(action=UserAction.DELETED, org_id=role.org_id, target=role)
            role.delete()
        return reassigned

    # ---- read authorization ----

    def get_role_for_read(self, actor, role_id, scopes=None, org_ids=None) -> Role:
        """Fetch a role the actor is allowed to READ, with display data
        attached for serialization. Built-ins are visible to any principal
        with ROLES.READ anywhere; a custom role in an org the actor cannot
        READ raises RoleNotFoundError (404 — no existence leak).

        `scopes` is the caller's pre-resolved cross-org scopes from the door
        gate's per-request cache. Only a built-in target needs them: a custom
        role is counted in its own org, so resolving them would be a wasted
        query. The custom branch passes `scope_org_ids=set()` rather than
        `None`: only built-in counting ever consults that argument, and no
        built-in can reach this branch, but an empty selection fails closed
        — counting nothing rather than everything — if that assumption is
        ever wrong.

        `org_ids` narrows the read like a list's `?org_ids=`: a custom role in
        another org raises RoleNotFoundError, and a built-in's counts cover only
        those orgs."""
        role, _ = self._get_role_with_read_access(actor=actor, role_id=role_id)
        if org_ids is not None and not role.is_built_in and role.org_id not in org_ids:
            raise RoleNotFoundError()
        scope_org_ids = (
            self.resolve_scope_org_ids(actor, org_ids=org_ids, scopes=scopes)
            if role.is_built_in
            else set()
        )
        self.attach_role_display(roles=[role], scope_org_ids=scope_org_ids)
        return role

    def get_role_for_read_in_org(
        self, actor, role_id, org_id=None, limit_to_org_ids=None
    ) -> tuple[Role, int, EffectivePermissions]:
        """Fetch a role the actor may READ, with the organization its items are read in.

        A custom role is read in its own organization and `org_id` is ignored. A
        built-in role belongs to none, so it is read in `org_id`, where the actor must
        hold ROLES READ too. Display data is not attached.

        Args:
            org_id: The organization to read a built-in role in.
            limit_to_org_ids: Hide every custom role outside these orgs, as for a
                request made with an API key.

        Returns:
            The role (`permissions_set` prefetched), the organization's id and the
            actor's permissions there.

        Raises:
            RoleNotFoundError: No such role, or a custom role the actor cannot read.
            FormValidationError: A built-in role without `org_id`.
            OrganizationNotFoundError: A built-in role read in an organization that does
                not exist or where the actor cannot read roles.
        """
        role, effective = self._get_role_with_read_access(actor=actor, role_id=role_id)
        if not role.is_built_in:
            if limit_to_org_ids is not None and role.org_id not in limit_to_org_ids:
                raise RoleNotFoundError()
            # A superadmin's read needed no resolve.
            if effective is None:
                effective = self._resolver.resolve(user=actor, org_id=role.org_id)
            return role, role.org_id, effective
        if org_id is None:
            raise _built_in_role_needs_org_id()
        return role, org_id, self._roles_reader_in(actor, org_id)

    def _roles_reader_in(self, actor, org_id: int) -> EffectivePermissions:
        """Return the actor's permissions in an organization where they may read roles.

        Raises:
            OrganizationNotFoundError: The organization does not exist, or the actor
                cannot read roles there; the two are answered alike.
        """
        if not Organization.objects.filter(pk=org_id).exists():
            raise OrganizationNotFoundError()
        try:
            effective = self._resolver.resolve(user=actor, org_id=org_id)
        except OrgMembershipRequiredError:
            raise OrganizationNotFoundError() from None
        if not effective.can(ResourceType.ROLES.value, Permission.READ):
            raise OrganizationNotFoundError()
        return effective

    def _get_role_with_read_access(self, actor, role_id):
        """Fetch a role the actor may READ; return (role, effective).

        `effective` is the caller's EffectivePermissions in the role's org,
        or None when no per-org resolve was needed — superadmin, or a
        built-in role (both visible without an org-scoped check). Raises
        RoleNotFoundError for a missing role, or one in an org the actor
        cannot READ (404 — no existence leak). Does NOT attach display
        data. Returning `effective` lets a caller (e.g. preview_delete)
        reuse the same resolve for a further verb check instead of
        resolving the (actor, org) pair again."""
        try:
            pk = int(role_id)
        except (TypeError, ValueError) as exc:
            raise RoleNotFoundError() from exc
        try:
            role = Role.objects.select_related("org").prefetch_related("permissions_set").get(pk=pk)
        except Role.DoesNotExist as exc:
            raise RoleNotFoundError() from exc

        if getattr(actor, "is_superadmin", False) or role.is_built_in:
            return role, None

        try:
            effective = self._resolver.resolve(user=actor, org_id=role.org_id)
        except OrgMembershipRequiredError as exc:
            raise RoleNotFoundError() from exc
        if not effective.can(ResourceType.ROLES.value, Permission.READ):
            raise RoleNotFoundError()
        return role, effective

    def _build_role_response(self, role_id) -> Role:
        """Fetch a role for a WRITE response without re-authorizing reads.
        The caller already passed the create/update authorization; the
        response must not re-apply the READ gate (a role granting
        CREATE/UPDATE without READ would otherwise 404 a committed write)."""
        role = (
            Role.objects.select_related("org").prefetch_related("permissions_set").get(pk=role_id)
        )
        # Only create, duplicate and update reach here, and each answers with a
        # custom role: `assert_mutable` rejects a built-in before an update
        # begins, and a duplicate is always custom. Only built-in counting consults
        # the scope. A custom role is counted in its own org,
        # which is exactly right for a write response even when the caller
        # holds CREATE/UPDATE without READ there.
        self.attach_role_display(roles=[role], scope_org_ids=set())
        return role

    # ---- cross-org list ----

    def list_built_in_roles(self, scope_org_ids, assignable_in=None, search=None) -> list[Role]:
        """The four built-in templates. `assignable_in` (a
        {org_id: EffectivePermissions} map, or None for no filtering) keeps
        only the ones the caller may assign — by **union** across the
        requested orgs, since the list is global while assignability is
        per-org. A single requested org therefore gives an exact answer and
        several give a superset.

        `scope_org_ids` (`Optional[set[int]]`, required) is forwarded to
        `attach_role_display` for the holder count: `None` means no filter at
        all (superadmin, count every organization), `set()` means an empty
        selection (count nothing) — the two are opposites, never test one by
        truthiness."""
        qs = (
            Role.objects.filter(is_built_in=True, org__isnull=True)
            .order_by("name")
            .prefetch_related("permissions_set")
        )
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(description__icontains=search))
        roles = list(qs)
        if assignable_in is not None:
            roles = [
                role
                for role in roles
                if any(
                    self.is_assignable_by(effective, role, org_id)
                    for org_id, effective in assignable_in.items()
                )
            ]
        self.attach_role_display(roles=roles, scope_org_ids=scope_org_ids)
        return roles

    def is_assignable_by(self, effective, role, org_id) -> bool:
        """Whether `effective` may assign `role` in `org_id`: a structurally
        valid membership target, and within the caller's escalation ceiling.

        The boolean twin of the two assertions `MembershipManagementService`
        runs before a write, so the picker cannot offer a role the write
        would refuse."""
        return UserManagementGuards.role_is_assignable(role, org_id) and effective.covers(
            EffectivePermissions.bits_of(role)
        )

    def resolve_assignable_scopes(self, actor, org_ids, scopes=None):
        """{org_id: EffectivePermissions} for the assignability filter, or None
        when no filtering applies — the parameter was absent, or the caller is
        a superadmin who may assign anything.

        Reuses the door gate's per-request `_rbac_org_scopes` cache, so the
        filter costs no additional query."""
        if org_ids is None or getattr(actor, "is_superadmin", False):
            return None
        if scopes is None:
            scopes = self._org_access.resolve_all(user=actor)
        requested = set(org_ids)
        return {scope.org.id: scope.effective for scope in scopes if scope.org.id in requested}

    def list_custom_roles(self, actor, org_ids, scopes=None, assignable_in=None, search=None):
        """Return a queryset of custom roles across the orgs the actor may
        READ. `org_ids` (list) restricts to those orgs — a forbidden id
        raises PermissionDenied (fail-loud). `org_ids=None` means every
        readable org. Superadmin reads all orgs. `scopes` is the caller's
        pre-resolved cross-org scopes (from the door gate's per-request
        cache); when None the base resolves them itself. `search` applies a
        case-insensitive filter on name and description."""
        base_qs = (
            Role.objects.filter(is_built_in=False)
            .select_related("org")
            .prefetch_related("permissions_set")
            .order_by("org__name", "name")
        )
        scoped = self.apply_org_scope(
            actor=actor,
            org_ids=org_ids,
            base_qs=base_qs,
            org_field="org_id",
            scopes=scopes,
        )
        if search:
            scoped = scoped.filter(Q(name__icontains=search) | Q(description__icontains=search))
        if assignable_in is None:
            return scoped
        # Each custom role lives in exactly one org, so it is compared there.
        # Filtered in Python because a bitmask-subset test across a role's
        # several permission rows is not a clean SQL predicate, and before
        # pagination so pages stay full and consistent. The candidate set is
        # only the requested orgs' custom roles.
        return [
            role
            for role in scoped
            if role.org_id in assignable_in
            and self.is_assignable_by(assignable_in[role.org_id], role, role.org_id)
        ]

    # ---- display attributes ----

    def attach_role_display(self, roles, scope_org_ids) -> None:
        """Attach `_perm_rows`, `_effective_org_id`, `_assigned_count` and
        `_assigned_by_org`, all read by RoleResponseSerializer.

        `scope_org_ids` is required rather than defaulted on purpose: a
        built-in role is one row shared by every org, so a call site that
        omitted the scope would publish a global cross-org total. `None` means
        no filter (superadmin); an empty set means no org is in scope. This
        mirrors `resolve_for_write`, whose `action` is required so that every
        call site states which verb it authorizes.

        Custom roles ignore the scope: a custom role's holders can only be in
        its own org, and the caller was already authorized against that role
        there.
        """
        custom = [role for role in roles if not role.is_built_in]
        built_in = [role for role in roles if role.is_built_in]
        self._attach_assigned_counts(roles=custom, org_id=None)
        self._attach_custom_assigned_breakdown(roles=custom)
        self._attach_built_in_assigned_counts(roles=built_in, scope_org_ids=scope_org_ids)
        for role in roles:
            role._perm_rows = list(role.permissions_set.all())
            role._effective_org_id = role.org_id

    @staticmethod
    def _attach_custom_assigned_breakdown(roles) -> None:
        """The one-entry breakdown for a custom role. Needs no query: the org
        is the role's own, `_attach_assigned_counts` has already counted it,
        and `role.org` is select_related by every caller."""
        for role in roles:
            count = getattr(role, "_assigned_count", 0)
            role._assigned_by_org = (
                [{"org": {"id": role.org_id, "name": role.org.name}, "count": count}]
                if role.org_id is not None and count
                else []
            )

    @staticmethod
    def _attach_built_in_assigned_counts(roles, scope_org_ids) -> None:
        """Per-org holder counts for built-in roles, restricted to
        `scope_org_ids` (`None` = every org).

        The Superadmin row is excluded. Its authority is the
        `User.is_superadmin` flag, so the only memberships carrying that role
        are the bootstrap rows migration 0211 deliberately retained -- a count
        over them reports how many bootstrap rows survived a migration, not how
        many superadmins exist. It would also tell a delegated admin that a
        platform superadmin is attached to their org, which `attach_admins`
        withholds for the same reason.

        Ordering is applied in Python, not by the query: `.values().annotate()`
        groups by the `values()` fields, so an `order_by(Lower("org__name"))`
        would pull that expression into the GROUP BY.
        """
        for role in roles:
            role._assigned_count = 0
            role._assigned_by_org = []
        countable = [role for role in roles if role.name != BuiltInRole.SUPERADMIN]
        if not countable or (scope_org_ids is not None and not scope_org_ids):
            return
        rows = OrganizationUser.objects.filter(role_id__in=[role.id for role in countable])
        if scope_org_ids is not None:
            rows = rows.filter(org_id__in=scope_org_ids)
        by_role = defaultdict(list)
        for row in rows.values("role_id", "org_id", "org__name").annotate(c=Count("id")):
            by_role[row["role_id"]].append(
                {
                    "org": {"id": row["org_id"], "name": row["org__name"]},
                    "count": row["c"],
                }
            )
        for role in countable:
            entries = sorted(
                by_role.get(role.id, []), key=lambda entry: entry["org"]["name"].lower()
            )
            role._assigned_by_org = entries
            role._assigned_count = sum(entry["count"] for entry in entries)

    # ---- internals ----

    def _get_locked_role(self, role_id, *, to_delete: bool = False) -> Role:
        """Fetch a role with its row locked until the transaction ends.

        A save or a duplicate changes no key of the row, so it takes the lock that
        leaves foreign-key checks alone (FOR NO KEY UPDATE): an item created meanwhile
        can still write its rules for the role. Saves, duplicates and deletes of one
        role still wait for each other. A delete takes the whole row.
        """
        try:
            pk = int(role_id)
        except (TypeError, ValueError) as exc:
            raise RoleNotFoundError() from exc
        try:
            return Role.objects.select_for_update(no_key=not to_delete).get(pk=pk)
        except Role.DoesNotExist as exc:
            raise RoleNotFoundError() from exc

    def _fetch_role_or_404(self, role_id) -> Role:
        """Non-locking role fetch for read-only paths (e.g. preview_delete).
        A bad or missing id surfaces as RoleNotFoundError (404)."""
        try:
            pk = int(role_id)
        except (TypeError, ValueError) as exc:
            raise RoleNotFoundError() from exc
        try:
            return Role.objects.get(pk=pk)
        except Role.DoesNotExist as exc:
            raise RoleNotFoundError() from exc

    def assert_can(self, effective, action) -> None:
        """Verb gate override with a roles-specific message. `effective` must
        include `action` on ROLES. Callers resolve once — which also raises
        OrgMembershipRequiredError for a non-member — and pass the result here.
        Superadmin's EffectivePermissions.can() returns True for every action."""
        if not effective.can(ResourceType.ROLES.value, action):
            raise PermissionDenied(
                "You do not have permission to manage roles in this organization."
            )

    @staticmethod
    def _assert_not_own_role(actor, role) -> None:
        """Refuse deleting a role the caller holds. The delete reassigns every
        holder to Viewer, so it would demote the caller mid-request. No
        superadmin branch is needed: a superadmin holds no membership rows, so
        this never matches for them."""
        if OrganizationUser.objects.filter(
            user_id=getattr(actor, "id", None), role_id=role.id
        ).exists():
            raise SelfRoleDeletionError()

    @staticmethod
    def _landing_role_of_holders() -> Role:
        """Return the built-in Viewer role, which the holders of a deleted role are moved to."""
        return Role.objects.prefetch_related("permissions_set").get(
            name=BuiltInRole.VIEWER, is_built_in=True, org__isnull=True
        )

    @staticmethod
    def _assert_holders_may_land_on(landing_role, *, effective, role) -> None:
        """Hold the move of a deleted role's holders to the assignment ceiling.

        Moving them is an assignment of `landing_role` by the actor, in the role's
        organization: the same two checks a membership change runs. A role nobody
        holds moves nobody and is not checked.

        Raises:
            PermissionEscalationError: Somebody holds the role and `landing_role`
                gives more than the actor holds.
        """
        if not OrganizationUser.objects.filter(role_id=role.id).exists():
            return
        assert_within_ceiling(effective, EffectivePermissions.bits_of(landing_role))
        assert_role_assignment_allowed(effective=effective, role=landing_role, org_id=role.org_id)

    @staticmethod
    def _assert_name_available(org_id, name, exclude_role_id) -> None:
        clash = Role.objects.filter(org_id=org_id, name__iexact=name)
        if exclude_role_id is not None:
            clash = clash.exclude(pk=exclude_role_id)
        if clash.exists():
            raise RoleNameConflictError()

    def _apply_access_changes(
        self, role, changes, actor, *, dry_run: bool
    ) -> RoleAccessChangeSummary:
        """Write the access a partial update names; return what changed."""
        if not _ACCESS_CHANGE_KEYS & changes.keys():
            return RoleAccessChangeSummary(lines=[], changed=False)
        return self._access_editor.apply(
            role=role,
            changes=self._access_changes(
                changes.get("permissions"),
                changes.get("auto_grant_new_entities"),
                changes.get("entity_permission_changes"),
                changes.get("give_actions_everywhere"),
                changes.get("remove_actions_everywhere"),
                changes.get("keep_existing_item_actions"),
            ),
            actor=actor,
            dry_run=dry_run,
        )

    @staticmethod
    def _access_changes(
        permissions,
        auto_grant_new_entities,
        entity_permission_changes,
        give_actions_everywhere,
        remove_actions_everywhere,
        keep_existing_item_actions,
    ) -> RoleAccessChanges:
        """Adapt the validator's cleaned shapes onto the editor's input. Collapsing
        `permissions` into a mapping cannot lose an entry -- RoleValidationService
        rejects a duplicate resource_type. `permissions=None` leaves the Default
        Actions untouched."""
        return RoleAccessChanges(
            default_actions=(
                None
                if permissions is None
                else {entry["resource_type"]: entry["bitmask"] for entry in permissions}
            ),
            auto_grant_new_entities=auto_grant_new_entities or {},
            entity_rules=[
                EntityRuleChange(
                    kind=kind_for(change["entity_kind"]),
                    entity_id=change["entity_id"],
                    mask=change["bitmask"],
                    include_inside=change.get("include_inside", False),
                )
                for change in entity_permission_changes or ()
            ],
            give_actions_everywhere={
                kind_for(giving["entity_kind"]): giving["bitmask"]
                for giving in give_actions_everywhere or ()
            },
            remove_actions_everywhere={
                kind_for(removal["entity_kind"]): removal["bitmask"]
                for removal in remove_actions_everywhere or ()
            },
            keep_existing_item_actions=keep_existing_item_actions,
        )
