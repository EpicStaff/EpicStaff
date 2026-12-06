"""Who has access to one item: what every role of an organization may do with it, and why."""

from collections import defaultdict
from dataclasses import dataclass

from django.db.models import IntegerField, Model, OuterRef, Q, QuerySet, Subquery, Value
from django.db.models.functions import Coalesce, Lower

from rbac.access.entity_permissions._role_access_rows import _action_codes, _rule_source
from rbac.access.entity_permissions.kinds import EntityPermissionKind
from rbac.models import Role, RolePermission
from rbac.models.enums import BuiltInRole

_BUILT_IN_ROLE = "built_in_role"

# A role's Default Actions for the resource type of the item reported on.
_DEFAULT_MASK = "role_default_mask"


@dataclass(frozen=True, kw_only=True)
class RoleAccessRow:
    """One role and what it may do with one item.

    Attributes:
        actions: The codes of the actions the role holds on the item, in catalog order.
        source: Where `actions` come from: "built_in_role" (a built-in role's Default
            Actions), "own" (the role's rule on the item), "inherited" (the rule of a
            folder above a file or folder) or "default_actions".
        inherited_from: The path of the folder whose rule gives `actions`, for "inherited".
    """

    role_id: int
    role_name: str
    is_built_in: bool
    actions: list[str]
    source: str
    inherited_from: str | None


class RoleAccessReport:
    """Says what every role of one organization may do with an item, and why.

    The roles are the organization's custom roles and the built-in roles, built-in roles
    first, each group by name. The built-in Superadmin is left out: its holders' authority
    comes from their account, not from the role, which holds nothing. A built-in role
    takes no own rules, so its Default Actions answer for it.

    Two queries whatever the number of roles: the roles with their Default Actions for
    the item's resource type, and the rules that may decide for the item (for a file or
    folder, also the rules of the folders above it).

    Nothing is checked about who asks: the caller has made sure the item is one the
    organization reaches, outside the recycle bin, and that the report may be shown.

    Args:
        org_id: The organization whose roles are reported.
    """

    def __init__(self, org_id: int):
        self._org_id = org_id

    def for_entity(self, kind: EntityPermissionKind, entity: Model) -> list[RoleAccessRow]:
        """Return a row for every role, with its actions on `entity`, an item of `kind`."""
        rules_by_role = self._rules_by_role(kind, entity)
        return [
            self._row(kind, entity, role, rules_by_role.get(role.pk, {}))
            for role in self._roles(kind)
        ]

    def _roles(self, kind: EntityPermissionKind) -> QuerySet:
        default_mask = RolePermission.objects.filter(
            role=OuterRef("pk"), resource_type=kind.resource_type
        ).values("permissions")
        return (
            Role.objects.filter(
                Q(org_id=self._org_id, is_built_in=False) | Q(org__isnull=True, is_built_in=True)
            )
            .exclude(is_built_in=True, name=BuiltInRole.SUPERADMIN)
            .annotate(
                **{
                    _DEFAULT_MASK: Coalesce(
                        Subquery(default_mask), Value(0), output_field=IntegerField()
                    )
                }
            )
            .only("name", "is_built_in")
            .order_by("-is_built_in", Lower("name"), "pk")
        )

    def _rules_by_role(
        self, kind: EntityPermissionKind, entity: Model
    ) -> dict[int, dict[Model, int]]:
        """The rules of the organization's custom roles that may decide for `entity`, by role
        and then by the item each is on."""
        link = kind.link_field
        item_fields = ("org", "active", *kind._rule_item_fields)
        rules = (
            kind.rule_model.objects.filter(
                kind._rules_deciding_for(entity), role__org_id=self._org_id
            )
            .select_related(link)
            .only("role", "permissions", *(f"{link}__{field}" for field in item_fields))
        )
        rules_by_role: dict[int, dict[Model, int]] = defaultdict(dict)
        for rule in rules:
            rules_by_role[rule.role_id][getattr(rule, link)] = rule.permissions
        return rules_by_role

    @staticmethod
    def _row(
        kind: EntityPermissionKind, entity: Model, role: Role, rules: dict[Model, int]
    ) -> RoleAccessRow:
        mask = kind._actions_by_rules(rules, default_mask=getattr(role, _DEFAULT_MASK))(entity)
        inherited_from = kind._inherited_from(entity, rules)
        return RoleAccessRow(
            role_id=role.pk,
            role_name=role.name,
            is_built_in=role.is_built_in,
            actions=_action_codes(kind, entity, kind._on_shared_item(entity, mask)),
            source=_BUILT_IN_ROLE
            if role.is_built_in
            else _rule_source(rules.get(entity), inherited_from),
            inherited_from=inherited_from,
        )
