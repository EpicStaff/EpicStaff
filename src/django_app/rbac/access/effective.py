from collections.abc import Mapping
from dataclasses import dataclass, field

from rbac.access.bitmask import bitmask_to_actions
from rbac.access.catalog import (
    RESOURCE_TYPE_METADATA,
    grantable_bits_for,
)
from rbac.models.enums import Permission


@dataclass
class EffectivePermissions:
    """The resolved permission state of one principal in one organization.

    `is_superadmin=True` bypasses all permission checks (`can` and
    `can_by_default` return True unconditionally; `to_action_codes` returns "*").

    Both maps go from a resource type (string code) to a Permission bitmask
    integer. A missing key means no actions on that resource type.

    `by_resource` holds the permissions for new items: what the role may do on an item
    that has no rule of its own. Creating an item and the escalation ceiling
    (`covers`) read only this map.

    `allowed_by_resource` holds the computed mask: the permissions for new items plus the
    actions of the role's own per-item rules, so "the role has this action on at
    least one item of the type". It is the resource-type gate (`can`) and what
    the interface is told; which items the action reaches is decided per item.
    Left out, it equals `by_resource`: a principal without per-item rules.
    """

    is_superadmin: bool
    role: object | None  # Role instance; None for superadmin, or for a role not created yet
    by_resource: dict[str, int] = field(default_factory=dict)
    allowed_by_resource: dict[str, int] | None = None

    def __post_init__(self) -> None:
        if self.allowed_by_resource is None:
            self.allowed_by_resource = self.by_resource

    def can(self, resource_type: str, action: Permission) -> bool:
        """Whether the resource-type gate passes: the action is held on some item of the type.

        Passing it does not grant the action on a particular item.
        """
        if self.is_superadmin:
            return True
        return bool(self.allowed_by_resource.get(resource_type, 0) & int(action))

    def can_by_default(self, resource_type: str, action: Permission) -> bool:
        """Whether the action is among the permissions for new items of the resource type."""
        if self.is_superadmin:
            return True
        return bool(self.default_mask(resource_type) & int(action))

    def default_mask(self, resource_type: str) -> int:
        """The permissions for new items of the resource type as a bitmask.

        A superadmin holds no map, so this is 0 for one: check `is_superadmin` first.
        """
        return self.by_resource.get(resource_type, 0)

    @property
    def has_entity_rules(self) -> bool:
        """Whether per-item rules may apply, so an item's actions need per-item resolution.

        True for every custom role, whether or not it has a rule yet: answering exactly
        would cost a query on each request. Superadmin, a principal without a role and
        built-in roles never have rules.
        """
        return not self.is_superadmin and self.role is not None and not self.role.is_built_in

    @staticmethod
    def bits_of(role) -> dict[str, int]:
        """A Role's permissions for new items per resource type, as `from_role` reads
        them. `role.permissions_set` should be prefetched by the caller."""
        return EffectivePermissions.from_role(role).by_resource

    @classmethod
    def from_role(cls, role) -> "EffectivePermissions":
        """Build a non-superadmin EffectivePermissions from a Role's
        permission rows. `role.permissions_set` should be prefetched by
        the caller when resolving many roles at once."""
        # Read once: without a prefetch every `.all()` is a query of its own.
        rows = list(role.permissions_set.all())
        return cls(
            is_superadmin=False,
            role=role,
            by_resource={row.resource_type: row.permissions for row in rows},
            # The union keeps the gate at least as wide as the permissions for new items of a
            # row whose computed mask was never written.
            allowed_by_resource={
                row.resource_type: row.allowed_permissions | row.permissions for row in rows
            },
        )

    def covers(self, by_resource: Mapping[str, int]) -> bool:
        """Whether every bit in `by_resource` is within these permissions.

        The escalation ceiling as a pure comparison, shared by role
        authoring (the bits being written into a role) and role assignment
        (the bits the assigned role grants) so the two cannot drift. A
        resource absent from this principal's map counts as zero, so requesting
        nothing on a resource is never an escalation. Superadmin covers
        everything.

        Compares against the permissions for new items, never the computed mask: an
        action held on some items only cannot be handed out as a default.

        Only the bits grantable **on that resource** are compared
        (`grantable_bits_for`). Grantability is per-resource -- `use` is an
        action of `secrets`, `flows` and `chats` only -- and a row written before
        the catalog settled (an older custom role, say) can still hold a bit
        that is not an action of its own resource. Comparing those lets dead
        data refuse a legitimate grant: historically, Org Admin (`flows: 31`)
        could not assign Viewer (`flows: 66`), whose USE bit was at the time enforced
        nowhere for flows.
        """
        if self.is_superadmin:
            return True
        return all(
            not (
                (mask & grantable_bits_for(resource_type)) & ~self.by_resource.get(resource_type, 0)
            )
            for resource_type, mask in by_resource.items()
        )

    def to_action_codes(self) -> str | dict[str, list[str]]:
        """Serialize for the wire — either "*" (superadmin) or
        {resource_type: [action_code, ...]}.

        Reports the computed mask, not the permissions for new items: the interface
        offers an action when the role holds it on at least one item.

        Iterates the catalog (not the map) so every catalog
        resource_type is always a key in the response — missing or
        zero-bitmask resources surface as []. Stable response shape
        simplifies FE iteration."""
        if self.is_superadmin:
            return "*"
        return {
            entry["code"]: bitmask_to_actions(
                self.allowed_by_resource.get(entry["code"], 0),
                applicable=entry["applicable_actions"],
            )
            for entry in RESOURCE_TYPE_METADATA
        }
