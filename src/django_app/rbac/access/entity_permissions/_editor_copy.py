"""The copy of one role's stored access onto a role just created."""

from typing import NamedTuple

from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions._editor_diff import _AutoGrantChange, _DefaultActionsChange
from rbac.access.entity_permissions._editor_lines import (
    _ChangeLines,
    _plural,
    _told_without_hidden_number,
)
from rbac.access.entity_permissions.kinds import EntityPermissionKind
from rbac.access.entity_permissions.registry import ENTITY_PERMISSION_KINDS
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models import Role, RolePermission


class RoleAccessCopyResult(NamedTuple):
    """What a copy did: whether the own rules were copied, and the audit lines saying so."""

    rules_copied: bool
    lines: list[str]


class _RoleAccessCopy:
    """Writes a source role's Default Actions, new-items settings and own rules onto a new role.

    Own rules name items of the source's organization, so they are copied only into
    that organization. Every one of them is: rules on items the copier cannot view and
    on items in the recycle bin are part of the role too. A built-in source belongs to
    no organization and holds no rules: its copy counts as a copy with its rules.
    The computed mask is not written here.
    """

    def __init__(self, source: Role, target: Role, actor: EffectivePermissions):
        self._source = source
        self._target = target
        self._actor_resolver = EntityPermissionResolver(actor, target.org_id)

    @property
    def copies_own_rules(self) -> bool:
        return self._source.org_id in (None, self._target.org_id)

    def write(self) -> list[str]:
        """Write the copy: the Default Actions, the new-items settings and the own rules.

        Returns the audit lines, worded as a role's creation words them: each Default
        Actions and new-items setting that differs from a new role's, then one counted
        line for all the own rules: a number counts the rules on items the copier can
        view, the others are told without one and never named.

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
        copied = hidden = 0
        if self.copies_own_rules and not self._source.is_built_in:
            for kind in ENTITY_PERMISSION_KINDS.values():
                kind_copied, kind_hidden = self._copy_rules(kind)
                copied += kind_copied
                hidden += kind_hidden
        return [
            *(
                _ChangeLines._default_actions_line(_DefaultActionsChange(resource_type, 0, mask))
                for resource_type, mask, _ in rows
                if mask
            ),
            *(
                _ChangeLines._auto_grant_line(_AutoGrantChange(resource_type, False))
                for resource_type, _, auto_grant in rows
                if not auto_grant
            ),
            *self._rules_line(copied, hidden),
        ]

    @staticmethod
    def _rules_line(copied: int, hidden: int) -> list[str]:
        """Return "Copied 3 own rules and some on items you don't have access to.", or no
        line for no rule."""
        if not copied:
            return []
        rules = _told_without_hidden_number(
            copied - hidden,
            any_hidden=bool(hidden),
            counted=lambda count: f"{count} own {_plural('rule', count)}",
            hidden_too="some on items you don't have access to",
            hidden_only="own rules on items you don't have access to",
        )
        return [f"Copied {rules}."]

    def _copy_rules(self, kind: EntityPermissionKind) -> tuple[int, int]:
        """Copy the rules of one kind; return how many, and how many are on hidden items.

        Hidden: items the copier cannot view, judged as if restored from the recycle bin.
        """
        item_id = f"{kind.link_field}_id"
        rules = list(
            kind.rule_model.objects.filter(role=self._source).values_list(item_id, "permissions")
        )
        kind.rule_model.objects.bulk_create(
            [
                kind.rule_model(role=self._target, permissions=permissions, **{item_id: entity_id})
                for entity_id, permissions in rules
            ]
        )
        if not rules:
            return 0, 0
        viewable = (
            self._actor_resolver.accessible(kind, include_binned=True)
            .filter(pk__in=[entity_id for entity_id, _ in rules])
            .count()
        )
        return len(rules), len(rules) - viewable
