"""The escalation ceiling: nobody hands out, through a role, an action they do not hold themselves."""

from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType

from django.db.models import IntegerField, Model, OuterRef, Subquery, Value
from django.db.models.expressions import Expression

from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions.errors import (
    _denial_body,
    _DenialWording,
    _denied_entities,
    _within_named_limit,
)
from rbac.access.entity_permissions.kinds import _NARROWED_ROW_COUNT, EntityPermissionKind
from rbac.access.entity_permissions.registry import ENTITY_PERMISSION_KINDS, _has_auto_grant
from rbac.exceptions import PermissionEscalationError
from rbac.models import Role, RolePermission
from rbac.models.enums import Permission

# The stored rule of the role and of the actor's role on an item; None is "no own rule".
_ROLE_RULE = "role_rule_mask"
_ACTOR_RULE = "actor_rule_mask"


@dataclass(frozen=True)
class RoleAccessSnapshot:
    """A role's access at one moment: before a save, or after it.

    Attributes:
        default_actions: The Default Actions per resource type, as a bit mask; a type
            left out has none.
        auto_grant_new_entities: Whether the Default Actions apply to items other roles
            create, per resource type that has this setting.
        entity_rules: The role's own rules on the items whose rule the save writes or
            removes, by kind and item id; None is "no own rule". Those are the items it
            names and those it changes without naming them: a rule kept on a Default
            Actions change, taken along by a folder's reset, or reached by giving or
            removing actions everywhere. On every other item the role's rules are the
            stored ones.
    """

    default_actions: Mapping[str, int]
    auto_grant_new_entities: Mapping[str, bool]
    entity_rules: Mapping[tuple[EntityPermissionKind, int], int | None]


# What a whole role is measured from: no Default Actions and no new-items setting on.
_NOTHING_HELD = RoleAccessSnapshot(default_actions={}, auto_grant_new_entities={}, entity_rules={})


class _Access:
    """One side of a comparison: the Default Actions and the own rules somebody holds."""

    default_actions: Mapping[str, int] = MappingProxyType({})

    def named_item_ids(self, kind: EntityPermissionKind) -> set[int]:
        """Return the items of the kind this side names a rule for, stored or not."""
        return set()

    def rules_at(self, kind: EntityPermissionKind, points: Sequence[Model]) -> dict[Model, int]:
        """Return this side's own rules among the rule points of the kind."""
        return {}

    def actions_on(
        self, kind: EntityPermissionKind, points: Sequence[Model]
    ) -> Callable[[Model], int]:
        """Return the function giving a rule point of the kind this side's actions on it."""
        default_mask = self.default_actions.get(kind.resource_type, 0)
        return kind._actions_by_rules(self.rules_at(kind, points), default_mask=default_mask)


class _NoAccess(_Access):
    """Holds nothing anywhere: what a whole role is measured from."""


class _RoleAccess(_Access):
    """A role's access as a snapshot gives it: the stored rules, replaced where it names an item."""

    def __init__(self, snapshot: RoleAccessSnapshot):
        self.default_actions = snapshot.default_actions
        self._named_rules = snapshot.entity_rules

    def named_item_ids(self, kind: EntityPermissionKind) -> set[int]:
        return {entity_id for named_kind, entity_id in self._named_rules if named_kind == kind}

    def rules_at(self, kind: EntityPermissionKind, points: Sequence[Model]) -> dict[Model, int]:
        masks = {
            point: self._named_rules.get((kind, point.pk), getattr(point, _ROLE_RULE))
            for point in points
        }
        return {point: mask for point, mask in masks.items() if mask is not None}


class _ActorAccess(_Access):
    """What the actor holds: the Default Actions of their role and its stored rules."""

    def __init__(self, actor: EffectivePermissions):
        self.default_actions = actor.by_resource

    def rules_at(self, kind: EntityPermissionKind, points: Sequence[Model]) -> dict[Model, int]:
        masks = {point: getattr(point, _ACTOR_RULE) for point in points}
        return {point: mask for point, mask in masks.items() if mask is not None}


@dataclass(frozen=True)
class _AccessGain:
    """What a role holds after a change and did not hold before it.

    What the role loses is never looked at: taking an action away is always allowed.
    """

    before: _Access
    after: _Access

    def default_actions(self) -> dict[str, int]:
        """Return the Default Actions gained, per resource type."""
        return {
            resource_type: mask & ~self.before.default_actions.get(resource_type, 0)
            for resource_type, mask in self.after.default_actions.items()
        }

    def named_item_ids(self, kind: EntityPermissionKind) -> set[int]:
        return self.before.named_item_ids(kind) | self.after.named_item_ids(kind)

    def on_items(
        self, kind: EntityPermissionKind, points: Sequence[Model], below: Sequence[Model] = ()
    ) -> Iterator[tuple[Model, int]]:
        """Yield each rule point of the kind, then each item of `below`, with the actions
        gained on it.

        The rules are read from the points alone: an item of `below` holds none.
        """
        held_before = self.before.actions_on(kind, points)
        held_after = self.after.actions_on(kind, points)
        for item in [*points, *below]:
            yield item, held_after(item) & ~held_before(item)


class _RulePoints:
    """Reads the items of a kind at which the role's actions and the actor's are compared.

    They are the items the role or the actor has an own rule on, and the items a save
    names. On every other item both sides hold what the comparison already knows
    without reading it: their Default Actions, or for a file or folder what the
    nearest of these points above it gives. One exception: a binned row of another
    batch below a binned folder point is narrowed by that folder's rule, so every such
    row is read too and compared like a point (`kind._rows_narrowed_below`, one more
    query, only when there are binned folder points; rows answered alike are read as one
    group). So the cost follows the number of rules, and of the folders holding rows
    binned below binned folders, never the number of items.

    Only what the organization can reach is read. An item in the recycle bin is
    among it (`_rule_point_rows`): its rules apply again once it is restored, so they
    are held to the ceiling now; a binned folder's rule reaches what was binned under
    it, never a stored item that took its path. Each point carries
    the stored rule of the role and of the actor's role. A built-in role, a superadmin
    and a principal without a role cannot have rules: no rule table is read for them.
    """

    def __init__(self, actor: EffectivePermissions, org_id: int, role: Role):
        if role.org_id not in (None, org_id):
            raise ValueError(f"The role {role.pk} does not belong to the organization {org_id}.")
        self._org_id = org_id
        self._role = None if role.is_built_in else role
        self._actor_role = actor.role if actor.has_entity_rules else None

    def of(self, kind: EntityPermissionKind, named_item_ids: Collection[int]) -> list[Model]:
        """Return the rule points of the kind, in one query; none is run without a rule to find."""
        # NOTE: every rule point of both roles is loaded and compared in memory, which
        # is fine up to tens of thousands of rules on one kind. Beyond that, compare the
        # flat kinds in the database and keep the folder tree in memory.
        roles_with_rules = [role for role in (self._role, self._actor_role) if role is not None]
        if not roles_with_rules and not named_item_ids:
            return []
        ruled_item_ids = kind.rule_model.objects.filter(role__in=roles_with_rules).values(
            f"{kind.link_field}_id"
        )
        # One id list in one subquery, so the items are found by their primary key. An
        # OR of the two would keep Postgres from a semi-join and read every item of the
        # organization; an empty side drops out of the union.
        named_items = kind.model._base_manager.filter(pk__in=named_item_ids).values("pk")
        point_ids = ruled_item_ids.union(named_items, all=True)
        items = kind._rule_point_rows().filter(kind.org_scope_q(self._org_id))
        return list(
            items.filter(pk__in=point_ids)
            .annotate(
                **{
                    _ROLE_RULE: self._stored_rule(kind, self._role),
                    _ACTOR_RULE: self._stored_rule(kind, self._actor_role),
                }
            )
            .only("org", "active", kind.name_field, *kind._rule_item_fields)
            .order_by("pk")
        )

    @staticmethod
    def _stored_rule(kind: EntityPermissionKind, role: Role | None) -> Expression:
        if role is None:
            return Value(None, output_field=IntegerField())
        own_rule = kind.rule_model.objects.filter(role=role, **{kind.link_field: OuterRef("pk")})
        return Subquery(own_rule.values("permissions"))


@dataclass(frozen=True)
class _Excess:
    """Actions a role would gain on one item beyond what the actor holds on it.

    Attributes:
        entity_id: None for a group of rows binned below a binned folder.
        name: The item's name; None for an item that could not be read.
        viewable: Whether the actor can view the item. An item the actor cannot view,
            and any item in the recycle bin, is only ever counted, never named.
        count: How many items this stands for: a group of rows binned below a binned
            folder, which every rule answers alike, is one excess (`_NARROWED_ROW_COUNT`).
    """

    kind: EntityPermissionKind
    entity_id: int | None
    name: str | None
    actions: int
    viewable: bool
    count: int = 1


class _ItemActionsRule:
    """Every action a role gains on an item must be held by the actor on that item.

    Serves an own rule that gains actions, Default Actions that reach items the role
    has no rule on, and a whole role being handed to a person alike: each is a gain
    on items, compared with the actor at the rule points. On files a gain of the
    Default Actions is also compared at every own rule of the actor, whatever the role
    holds there: a file or folder moved or restored elsewhere follows the Default
    Actions (`kind._default_actions_gain_at_rule`).
    """

    def __init__(self, actor: EffectivePermissions, org_id: int, role: Role):
        self._actor = _ActorAccess(actor)
        self._org_id = org_id
        self._points = _RulePoints(actor, org_id, role)

    def excesses(self, gain: _AccessGain, kind: EntityPermissionKind) -> Iterator[_Excess]:
        """Yield the items of the kind on which the gain goes beyond the actor."""
        named_item_ids = gain.named_item_ids(kind)
        points = self._points.of(kind, named_item_ids)
        held_by_actor = self._actor.actions_on(kind, points)
        # Items no rule point speaks for (binned rows narrowed by a binned folder above
        # them); in the recycle bin, so never named: only counted.
        below = kind._rows_narrowed_below(points, self._org_id)
        gained_default_actions = gain.default_actions().get(kind.resource_type, 0)
        for point, gained in gain.on_items(kind, points, below):
            if getattr(point, _ACTOR_RULE, None) is not None:
                # A gain the role holds back from the item by a rule may still reach it
                # where items move (the kind decides): judged at the actor's own rule.
                gained |= kind._default_actions_gain_at_rule(point, gained_default_actions)
            # Only what a rule on the item may hold is an action on it; Create on a
            # flow, say, is held for the whole type and compared with the defaults.
            beyond = gained & ~held_by_actor(point) & int(kind._rule_actions_on(point))
            if beyond:
                yield _Excess(
                    kind=kind,
                    entity_id=point.pk,
                    name=getattr(point, kind.name_field),
                    actions=beyond,
                    viewable=point.active and bool(held_by_actor(point) & Permission.READ),
                    count=getattr(point, _NARROWED_ROW_COUNT, 1),
                )
        # A named item that is not there to compare is refused, not passed over.
        for entity_id in named_item_ids - {point.pk for point in points}:
            yield _Excess(kind=kind, entity_id=entity_id, name=None, actions=0, viewable=False)


class _DefaultActionsRule:
    """Every Default Action a role gains must be among the actor's own Default Actions.

    Decides for every item no rule point speaks for, the items yet to be created
    included, and for the resource types that have no per-item rules at all.
    """

    def __init__(self, actor: EffectivePermissions):
        self._actor = actor

    def assert_within(self, gain: _AccessGain) -> None:
        if not self._actor.covers(gain.default_actions()):
            raise _escalation()


class _NewItemsRule:
    """What a role gains on items other roles create later must be held by the actor on such items.

    A role holds a type's Default Actions on such an item while the type's new-items
    setting is on. So a save gives all of them when it turns the setting on or creates
    the role, the added ones when the setting was on already, and none while it stays
    off. The actor holds their own Default Actions on such an item under the same
    condition: their role has the setting on, or is built-in.
    """

    def __init__(self, actor: EffectivePermissions):
        self._actor = actor

    def assert_within(self, before: RoleAccessSnapshot, after: RoleAccessSnapshot) -> None:
        gained = self._gained(before, after)
        if not gained:
            return
        if not self._actor.covers(gained) or self._setting_is_off_for_actor(gained):
            raise _escalation()

    @staticmethod
    def _gained(before: RoleAccessSnapshot, after: RoleAccessSnapshot) -> dict[str, int]:
        """Return the Default Actions gained on new items, per resource type that gains any."""
        gained = {}
        for resource_type, default_actions in after.default_actions.items():
            # A type a snapshot leaves out is read the stricter way: on after, off before.
            is_on = after.auto_grant_new_entities.get(resource_type, True)
            was_on = before.auto_grant_new_entities.get(resource_type, False)
            held_before = before.default_actions.get(resource_type, 0) if was_on else 0
            if _has_auto_grant(resource_type) and is_on and default_actions & ~held_before:
                gained[resource_type] = default_actions & ~held_before
        return gained

    def _setting_is_off_for_actor(self, resource_types: Collection[str]) -> bool:
        if not self._actor.has_entity_rules:
            return False
        return RolePermission.objects.filter(
            role=self._actor.role, resource_type__in=resource_types, auto_grant_new_entities=False
        ).exists()


def _escalation(excesses: Sequence[_Excess] = ()) -> PermissionEscalationError:
    """Return the refusal, naming the items the actor can view and counting the others.

    Every refusal of the ceiling has this one shape: a refusal that is about no single
    item carries the same keys, empty. Like every refusal about items, it names at most
    `NAMED_DENIED_LIMIT` of them and counts the rest in `more_denied_count`.
    """
    denied = [
        entry
        for excess in excesses
        if excess.viewable
        for entry in _denied_entities(excess.kind, excess.entity_id, excess.name, excess.actions)
    ]
    named, more_count, hidden_left_out = _within_named_limit(denied)
    hidden_count = hidden_left_out + sum(excess.count for excess in excesses if not excess.viewable)
    sentences = [
        PermissionEscalationError.default_detail,
        _DenialWording(named, hidden_count, more_count).text(),
    ]
    error = PermissionEscalationError(detail=" ".join(filter(None, sentences)))
    error.context = _denial_body(named, hidden_count, more_count)
    return error


class EntityPermissionCeiling:
    """Holds what a role gives against the access of whoever saves or assigns the role.

    An action on an item may be given only by somebody who holds it on that item:
    by an own rule of their role, else by its Default Actions (a file or folder: the
    nearest folder rule first). An item the actor cannot view counts like any other.
    A superadmin holds everything and is never held back; the holder of a built-in
    role holds that role's Default Actions on every item.

    Both checks run one query per kind of item, and none for a kind where neither
    the role nor the actor can have a rule.
    """

    def assert_save_within(
        self,
        *,
        actor: EffectivePermissions,
        org_id: int,
        role: Role,
        before: RoleAccessSnapshot,
        after: RoleAccessSnapshot,
    ) -> None:
        """Refuse a save that gives the role an action the actor does not hold.

        Only what the save adds is checked; what it takes away is always allowed,
        also on items the actor cannot view. Turning the new-items setting on adds
        nothing on the items that exist.

        Args:
            actor: The permissions, in the organization, of whoever saves.
            org_id: The organization whose items the role's access is about.
            role: The role being saved, built-in or of this organization.
            before: The role's access as stored.
            after: The role's access as the save leaves it; names the same items.

        Raises:
            PermissionEscalationError: An action is added that the actor does not
                hold: among the Default Actions, on an item, or on the items other
                roles create later. Its `context` names the items the actor can view
                (`denied_entities`) and only counts the others (`hidden_denied_count`).
            ValueError: `role` belongs to another organization.
        """
        if actor.is_superadmin:
            return
        _NewItemsRule(actor).assert_within(before, after)
        gain = _AccessGain(before=_RoleAccess(before), after=_RoleAccess(after))
        gained_default_actions = gain.default_actions()
        kinds = [
            kind
            for kind in ENTITY_PERMISSION_KINDS.values()
            if gained_default_actions.get(kind.resource_type) or gain.named_item_ids(kind)
        ]
        self._assert_within(actor, org_id, role, gain, kinds)

    def assert_role_within(self, *, actor: EffectivePermissions, org_id: int, role: Role) -> None:
        """Refuse a role that holds more than the actor does: by default, on any item,
        or on the items other roles create later.

        The whole role is compared, as when it is handed to a person or copied:
        everything it holds counts as gained from nothing. A built-in role applies
        its Default Actions to new items, whatever its rows say.

        Args:
            actor: The permissions, in the organization, of whoever hands the role out.
            org_id: The organization the role is used in.
            role: A built-in role or one of this organization; its Default Actions and
                new-items settings are read from `permissions_set`, so prefetch it.

        Raises:
            PermissionEscalationError: The role holds an action the actor does not;
                see `assert_save_within` for what it names.
            ValueError: `role` belongs to another organization.
        """
        if actor.is_superadmin:
            return
        whole_role = self._stored_access(role)
        _NewItemsRule(actor).assert_within(_NOTHING_HELD, whole_role)
        gain = _AccessGain(before=_NoAccess(), after=_RoleAccess(whole_role))
        self._assert_within(actor, org_id, role, gain, ENTITY_PERMISSION_KINDS.values())

    @staticmethod
    def _stored_access(role: Role) -> RoleAccessSnapshot:
        """Return a role's Default Actions and new-items settings as stored; its rules stay stored."""
        # Read once: without a prefetch every `.all()` is a query of its own.
        rows = list(role.permissions_set.all())
        # A type left out is read as "on", which is what a built-in role always is.
        settings = (
            {}
            if role.is_built_in
            else {row.resource_type: row.auto_grant_new_entities for row in rows}
        )
        return RoleAccessSnapshot(
            default_actions={row.resource_type: row.permissions for row in rows},
            auto_grant_new_entities=settings,
            entity_rules={},
        )

    @staticmethod
    def _assert_within(
        actor: EffectivePermissions,
        org_id: int,
        role: Role,
        gain: _AccessGain,
        kinds: Iterable[EntityPermissionKind],
    ) -> None:
        items = _ItemActionsRule(actor, org_id, role)
        _DefaultActionsRule(actor).assert_within(gain)
        excesses = [excess for kind in kinds for excess in items.excesses(gain, kind)]
        if excesses:
            raise _escalation(excesses)


class EntityPermissionRoleAssignmentCheck:
    """Refuses assigning a role that holds more than the assigner does, on some item or
    on the items other roles create later.

    Registered with rbac's role-assignment checks at app load.
    """

    def assert_assignable(
        self, *, effective: EffectivePermissions, role: Role, org_id: int
    ) -> None:
        EntityPermissionCeiling().assert_role_within(actor=effective, org_id=org_id, role=role)
