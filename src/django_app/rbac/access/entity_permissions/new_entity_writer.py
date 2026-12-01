"""What a role's access to an item is at the moment the item is created."""

from collections.abc import Sequence

from django.db.models import Model, OuterRef, QuerySet, Subquery

from rbac.access.entity_permissions.kinds import EntityPermissionKind
from rbac.models import OrganizationUser

_NO_ACTIONS = 0


class _RolesKeptFromNewItems:
    """Reads which roles must not get their Default Actions on items just created.

    They are the custom roles of the item's organization that switched "apply the
    Default Actions to new items" off for the item's resource type, except the role of
    whoever created the item. That role is the creator's membership in the item's
    organization at this moment; an item without a creator, or created by someone who
    is no member there, exempts no role.
    """

    def __init__(self, kind: EntityPermissionKind):
        self._kind = kind

    def pairs(self, entities: Sequence[Model]) -> list[tuple[int, int]]:
        """Return (item id, role id) for every role an item must be hidden from, in one query."""
        creators_role = OrganizationUser.objects.filter(
            org_id=OuterRef("org_id"), user_id=OuterRef("created_by_id")
        ).values("role_id")
        # One filter() call, so every condition is about the same role of the organization.
        candidates = (
            self._created_rows(entities)
            .filter(
                org__roles__is_built_in=False,
                org__roles__permissions_set__resource_type=self._kind.resource_type,
                org__roles__permissions_set__auto_grant_new_entities=False,
            )
            .annotate(creators_role_id=Subquery(creators_role))
            .values_list("pk", "org__roles", "creators_role_id")
        )
        return [
            (entity_id, role_id)
            for entity_id, role_id, creators_role_id in candidates
            if role_id != creators_role_id
        ]

    def _created_rows(self, entities: Sequence[Model]) -> QuerySet:
        # The rows are read back as stored, through the base manager: a row is new
        # wherever it was created. A row the model keeps internal (a system secret) is
        # reached by no role, and a row without an organization (a built-in tool) has
        # no role to hide it from: the join to the organization's roles leaves it out.
        rows = self._kind.model._base_manager.filter(pk__in=[entity.pk for entity in entities])
        internal_rows = self._kind.model.internal_rows
        return rows if internal_rows is None else rows.exclude(internal_rows)


class NewEntityPermissionWriter:
    """Hides items just created from the roles that do not apply their Default Actions to new items.

    An item's actions for a role are its own rule, else the role's Default Actions, so
    "the Default Actions do not apply" can only be stored as an own rule with no
    actions. It is written once, when the item is created, and belongs to the whole
    role from then on: who created the item is never read again.

    Runs for every item created, in the transaction of the create: `rbac.apps` calls it
    on the first save of an item, and the managers of the item models on `bulk_create`.
    No create path calls it by hand. Besides `RolePermissionEditor` it is the only
    writer of own rules, and it records nothing in the user audit trail.
    """

    def write_for(self, kind: EntityPermissionKind, entities: Sequence[Model]) -> None:
        """Write a rule with no actions on each new item for every role it must be hidden from.

        Costs one SELECT, plus one INSERT when a role is to be kept from an item,
        whatever the number of items. A kind without the new-items setting (files)
        gets nothing. A rule an item already has is kept.

        Args:
            kind: The kind of the items.
            entities: Items just created, of any organizations.

        Raises:
            ValueError: An item has no primary key, so its row cannot be found:
                `bulk_create(ignore_conflicts=True)` does not say which rows it created.
        """
        if not kind.supports_auto_grant:
            return
        if any(entity.pk is None for entity in entities):
            raise ValueError(
                f"Cannot write the rules of new {kind.model.__name__} rows without their "
                "primary key; create them without ignore_conflicts."
            )
        item_id = f"{kind.link_field}_id"
        rules = [
            kind.rule_model(role_id=role_id, permissions=_NO_ACTIONS, **{item_id: entity_id})
            for entity_id, role_id in _RolesKeptFromNewItems(kind).pairs(entities)
        ]
        if rules:
            # A rule with no actions adds nothing to the computed mask of its resource
            # type (`RolePermission.allowed_permissions`), so no recompute follows.
            kind.rule_model.objects.bulk_create(rules, ignore_conflicts=True)
