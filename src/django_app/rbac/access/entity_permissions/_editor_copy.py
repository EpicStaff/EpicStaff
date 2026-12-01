"""The copy of one role's stored access onto a role just created."""

from rbac.access.entity_permissions.ceiling import RoleAccessSnapshot
from rbac.access.entity_permissions.kinds import EntityPermissionKind
from rbac.access.entity_permissions.registry import ENTITY_PERMISSION_KINDS
from rbac.models import Role, RolePermission


class _RoleAccessCopy:
    """Writes a source role's Default Actions, new-items settings and own rules onto a new role.

    Own rules name items of the source's organization, so they are copied only into
    that organization. Every one of them is: rules on items the copier cannot view and
    on items in the recycle bin are part of the role too. A built-in source belongs to
    no organization and holds no rules: its copy counts as a copy with its rules.
    The computed mask is not written here.
    """

    def __init__(self, source: Role, target: Role):
        self._source = source
        self._target = target

    @property
    def copies_own_rules(self) -> bool:
        return self._source.org_id in (None, self._target.org_id)

    def write(self) -> RoleAccessSnapshot:
        """Write the copy and return the target's Default Actions and new-items settings.

        One query to read the source's rows and one to insert them; then, within one
        organization, one read and one insert per rule table, whatever the number of rules.
        """
        rows = list(
            RolePermission.objects.filter(role=self._source).values_list(
                "resource_type", "permissions", "auto_grant_new_entities"
            )
        )
        RolePermission.objects.bulk_create(
            [
                RolePermission(
                    role=self._target,
                    resource_type=resource_type,
                    permissions=permissions,
                    auto_grant_new_entities=auto_grant,
                )
                for resource_type, permissions, auto_grant in rows
            ]
        )
        # A built-in source has no rule to read: the reads are skipped, not run empty.
        if self.copies_own_rules and not self._source.is_built_in:
            for kind in ENTITY_PERMISSION_KINDS.values():
                self._copy_rules(kind)
        return RoleAccessSnapshot(
            default_actions={resource_type: permissions for resource_type, permissions, _ in rows},
            auto_grant_new_entities={
                resource_type: auto_grant for resource_type, _, auto_grant in rows
            },
            entity_rules={},
        )

    def _copy_rules(self, kind: EntityPermissionKind) -> None:
        item_id = f"{kind.link_field}_id"
        rules = kind.rule_model.objects.filter(role=self._source).values_list(
            item_id, "permissions"
        )
        kind.rule_model.objects.bulk_create(
            [
                kind.rule_model(role=self._target, permissions=permissions, **{item_id: entity_id})
                for entity_id, permissions in rules
            ]
        )
