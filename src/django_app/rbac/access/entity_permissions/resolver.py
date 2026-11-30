"""What one principal may do on single items of an organization."""

from collections.abc import Iterable
from itertools import starmap
from typing import NamedTuple

from django.db import connection
from django.db.models import F, IntegerField, Model, QuerySet, Value
from django.db.models.lookups import Exact
from rest_framework.exceptions import APIException

from rbac.access.bitmask import bitmask_to_actions
from rbac.access.catalog import applicable_actions_for
from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions.errors import DeniedEntity, EntityPermissionDeniedError
from rbac.access.entity_permissions.kinds import EntityPermissionKind
from rbac.access.resolver import PermissionResolver, resolve_request_permissions
from rbac.models.enums import Permission
from rbac.scoping.fields import resolve_active_org_id

_MASK = "entity_permissions_mask"


class _ViewableItem(NamedTuple):
    id: int
    name: str
    mask: int


class _PrimaryKeys:
    """Reads the ids a request names as primary keys of one model, or refuses them.

    Validates and never converts: an id is a whole number that is not negative, or text
    made of the digits 0-9 alone, within the range of the primary key column. Read
    leniently, `5.5`, `True` or `" 5"` would become the id of another item and be
    answered for it; an id beyond the column would reach the database as a wrong type.
    """

    def __init__(self, model: type[Model]):
        # The column's range as Django knows it for the primary key's field type.
        _, self._highest = connection.ops.integer_field_range(model._meta.pk.get_internal_type())

    def read(self, entity_ids: Iterable[int | str], *, not_found: APIException) -> list[int]:
        """Return the ids as integers, each once, in the order given.

        Raises:
            not_found: An id is not written as a primary key of the model.
        """
        primary_keys = [self._read_one(entity_id) for entity_id in entity_ids]
        if None in primary_keys:
            raise not_found
        return list(dict.fromkeys(primary_keys))

    def _read_one(self, entity_id: object) -> int | None:
        if isinstance(entity_id, str):
            # The length is checked first: Python refuses to read very long digit strings.
            is_number = entity_id.isascii() and entity_id.isdigit()
            if not is_number or len(entity_id) > len(str(self._highest)):
                return None
            entity_id = int(entity_id)
        # `True` is an `int` to Python and would otherwise be read as the id 1.
        is_whole_number = isinstance(entity_id, int) and not isinstance(entity_id, bool)
        return entity_id if is_whole_number and 0 <= entity_id <= self._highest else None


class EntityPermissionResolver:
    """Answers what a principal may do on an item, and which items an action reaches.

    An item's actions are its own rule for the principal's role, else the role's
    Default Actions for the item's resource type. Access never comes from who created
    the item. Every answer stays inside one organization: an item of another
    organization, an item in the recycle bin and a row the model keeps internal have no
    actions, exactly like an item that does not exist.

    Args:
        effective: The principal's resolved permissions in the organization.
        org_id: The organization the answers are about.
    """

    def __init__(self, effective: EffectivePermissions, org_id: int):
        self._effective = effective
        self._org_id = org_id

    @classmethod
    def for_request(cls, request) -> "EntityPermissionResolver":
        """Return the resolver of the caller in the request's active org, built once per request."""
        resolver = getattr(request, "_entity_permission_resolver", None)
        if resolver is None:
            resolver = cls(resolve_request_permissions(request), resolve_active_org_id(request))
            request._entity_permission_resolver = resolver
        return resolver

    @classmethod
    def for_user(cls, user, org_id: int) -> "EntityPermissionResolver":
        """Return the resolver of `user` in `org_id`, for code that has no request.

        Raises:
            OrgMembershipRequiredError: `user` may not act in the organization.
        """
        return cls(PermissionResolver().resolve(user=user, org_id=org_id), org_id)

    def with_actions(
        self, kind: EntityPermissionKind, queryset: QuerySet | None = None
    ) -> QuerySet:
        """Return the organization's rows of the kind, each with `entity_permissions_mask`.

        The mask holds the principal's actions on the row. No rule table is read for a
        principal that cannot have rules.

        Args:
            queryset: Rows of `kind.model` to narrow. Defaults to the rows outside the
                recycle bin.
        """
        rows = kind.model._default_manager.all() if queryset is None else queryset
        rows = rows.filter(kind.org_scope_q(self._org_id))
        default_mask = self._default_mask(kind)
        if not self._effective.has_entity_rules:
            return rows.annotate(**{_MASK: Value(default_mask, output_field=IntegerField())})
        return kind.with_actions(rows, role=self._effective.role, default_mask=default_mask)

    def accessible(
        self,
        kind: EntityPermissionKind,
        action: Permission = Permission.READ,
        queryset: QuerySet | None = None,
    ) -> QuerySet:
        """Return `with_actions(kind, queryset)` narrowed to the rows the action reaches."""
        # NOTE: the mask is computed in WHERE and again in SELECT, so a flat kind costs
        # two probes of the rule table's unique index per row. Joining the rule table
        # instead would make it one, should a list ever get large enough to matter.
        return self.with_actions(kind, queryset).filter(
            Exact(F(_MASK).bitand(int(action)), int(action))
        )

    def mask_of(self, kind: EntityPermissionKind, entity: Model) -> int:
        """Return the principal's actions on `entity`; 0 for an item out of reach.

        Reads the mask a row from `with_actions` already carries, else asks the
        database once. The `entity_permissions_mask` on `entity` is trusted, so it must
        come from this resolver's `with_actions`, never from another principal's.
        """
        annotated_mask = getattr(entity, _MASK, None)
        if annotated_mask is not None:
            return annotated_mask
        mask = self.with_actions(kind).filter(pk=entity.pk).values_list(_MASK, flat=True).first()
        return mask or 0

    def can(self, kind: EntityPermissionKind, entity: Model, action: Permission) -> bool:
        """Return whether the principal holds `action` on `entity`."""
        return self._holds(self.mask_of(kind, entity), action)

    def assert_can(
        self,
        kind: EntityPermissionKind,
        entity_ids: Iterable[int],
        action: Permission,
        *,
        not_found: APIException,
    ) -> None:
        """Require `action` on every one of the items, all or nothing, in one query.

        An id the principal cannot view is answered like one that does not exist, and
        before anything else: then nothing is told about the other items either.

        Args:
            entity_ids: Primary keys as whole numbers or as the digits a request
                carries; a repeated id counts once.
            not_found: What the caller raises for an id that does not exist.

        Raises:
            not_found: An id is missing, out of reach, not viewable by the principal
                or not written as a primary key; the last is refused without a query.
            EntityPermissionDeniedError: Every item is viewable and some lack `action`;
                names them all, in the order they were asked for.
        """
        requested_ids = _PrimaryKeys(kind.model).read(entity_ids, not_found=not_found)
        viewable_rows = (
            self.accessible(kind)
            .filter(pk__in=requested_ids)
            .values_list("pk", kind.name_field, _MASK)
        )
        viewable = {item.id: item for item in starmap(_ViewableItem, viewable_rows)}
        if len(viewable) != len(requested_ids):
            raise not_found
        lacking = [
            viewable[entity_id]
            for entity_id in requested_ids
            if not self._holds(viewable[entity_id].mask, action)
        ]
        # Decided by the masks alone: an action without a code is refused all the same.
        if lacking:
            raise EntityPermissionDeniedError(
                denied=[
                    DeniedEntity(
                        entity_type=kind.code, id=item.id, name=item.name, action=action_code
                    )
                    for item in lacking
                    for action_code in self._action_codes(kind, int(action) & ~item.mask)
                ]
            )

    def actions_allowed(self, kind: EntityPermissionKind, mask: int) -> list[str]:
        """Return the codes of the kind's own actions held in `mask`, in catalog order."""
        return self._action_codes(kind, mask & int(kind.entity_actions))

    def _default_mask(self, kind: EntityPermissionKind) -> int:
        """The principal's actions on an item of the kind that no rule decides."""
        # Create is held for the whole resource type, so it stays next to the kind's
        # own actions. Any other bit is no action of the kind and grants nothing.
        holdable = int(kind.entity_actions | Permission.CREATE)
        if self._effective.is_superadmin:
            return holdable
        return self._effective.default_mask(kind.resource_type) & holdable

    @staticmethod
    def _action_codes(kind: EntityPermissionKind, mask: int) -> list[str]:
        return bitmask_to_actions(mask, applicable=applicable_actions_for(kind.resource_type))

    @staticmethod
    def _holds(mask: int, action: Permission) -> bool:
        return mask & int(action) == int(action)
