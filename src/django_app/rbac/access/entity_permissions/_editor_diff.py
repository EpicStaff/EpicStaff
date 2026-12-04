"""What one save changes in a role's stored access, and the writing of it."""

from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, NamedTuple

from django.db.models import Exists, Model, OuterRef

from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions.ceiling import RoleAccessSnapshot
from rbac.access.entity_permissions.kinds import EntityPermissionKind
from rbac.access.entity_permissions.registry import kinds_of
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models import Role, RolePermission

if TYPE_CHECKING:
    from rbac.access.entity_permissions.editor import EntityRuleChange, RoleAccessChanges

_ROW_KEY = ["role", "resource_type"]
# What a resource type holds while the role has no row for it.
_NO_ACTIONS = 0
_AUTO_GRANT_BY_DEFAULT = RolePermission._meta.get_field("auto_grant_new_entities").default


@dataclass(frozen=True)
class _DefaultActionsChange:
    resource_type: str
    before: int
    after: int


@dataclass(frozen=True)
class _AutoGrantChange:
    resource_type: str
    enabled: bool


class _ResetFolder(NamedTuple):
    """A folder whose removed rule takes the rules inside it along (`include_inside`)."""

    entity_id: int
    name: str


@dataclass(frozen=True)
class _OwnRuleChange:
    """One own rule that is added, changed or removed; None stands for "no rule".

    Attributes:
        name: The item's name; empty for a rule removed with its folder.
        inside_folder: The folder whose removal takes this rule along; None for a rule
            the save names. Such a rule is told in its folder's line, never on its own.
        hidden: The saver cannot view the item: it is counted, never named.
    """

    kind: EntityPermissionKind
    entity_id: int
    name: str
    before: int | None
    after: int | None
    inside_folder: _ResetFolder | None = None
    hidden: bool = False


@dataclass(frozen=True)
class _AccessDiff:
    """The differences between a role's stored access and what a save asks for.

    Holds only what really differs: saving what is already stored gives an empty diff.

    Attributes:
        stored_default_actions: The Default Actions before the save, by resource type;
            the changes are read against them.
        stored_auto_grant: The new-items setting before the save, by resource type.
    """

    default_actions: tuple[_DefaultActionsChange, ...]
    auto_grant: tuple[_AutoGrantChange, ...]
    rules: tuple[_OwnRuleChange, ...]
    stored_default_actions: Mapping[str, int]
    stored_auto_grant: Mapping[str, bool]

    @property
    def changed(self) -> bool:
        return bool(self.default_actions or self.auto_grant or self.rules)

    @property
    def kinds_with_changed_access(self) -> tuple[EntityPermissionKind, ...]:
        """The kinds whose items may get other actions: by a default or by an own rule."""
        by_default = (
            kind for change in self.default_actions for kind in kinds_of(change.resource_type)
        )
        by_rule = (change.kind for change in self.rules)
        return tuple(dict.fromkeys([*by_default, *by_rule]))

    @property
    def access_before(self) -> RoleAccessSnapshot:
        """The role's access as stored, at what the save changes."""
        return RoleAccessSnapshot(
            default_actions=self.stored_default_actions,
            auto_grant_new_entities=self.stored_auto_grant,
            entity_rules={(change.kind, change.entity_id): change.before for change in self.rules},
        )

    @property
    def access_after(self) -> RoleAccessSnapshot:
        """The role's access once the diff is written, at what the save changes."""
        default_actions = {
            **self.stored_default_actions,
            **{change.resource_type: change.after for change in self.default_actions},
        }
        # A type that gets its row by this save starts with the setting's default.
        auto_grant = {
            **dict.fromkeys(default_actions, _AUTO_GRANT_BY_DEFAULT),
            **self.stored_auto_grant,
            **{change.resource_type: change.enabled for change in self.auto_grant},
        }
        return RoleAccessSnapshot(
            default_actions=default_actions,
            auto_grant_new_entities=auto_grant,
            entity_rules={(change.kind, change.entity_id): change.after for change in self.rules},
        )


class _StoredAccess:
    """Reads the access a role has stored and compares a save's changes with it.

    Args:
        saver: The permissions, in the role's organization, of whoever saves: the rules
            a folder's removal takes along are told apart by whether the saver can view
            their items.
    """

    def __init__(self, role: Role, saver: EffectivePermissions):
        self._role = role
        self._saver = EntityPermissionResolver(saver, role.org_id)

    def diff_to(
        self, changes: "RoleAccessChanges", targets: Mapping[tuple[str, int], Model]
    ) -> _AccessDiff:
        """Return what `changes` would change.

        Args:
            targets: The items the rule changes are about, by kind code and id.
        """
        rows = self._rows()
        return _AccessDiff(
            default_actions=tuple(self._default_action_changes(rows, changes.default_actions)),
            auto_grant=tuple(self._auto_grant_changes(rows, changes.auto_grant_new_entities)),
            rules=tuple(self._rule_changes(changes.entity_rules, targets)),
            stored_default_actions={
                resource_type: default_actions
                for resource_type, (default_actions, _) in rows.items()
            },
            stored_auto_grant={
                resource_type: auto_grant for resource_type, (_, auto_grant) in rows.items()
            },
        )

    def _rows(self) -> dict[str, tuple[int, bool]]:
        """Default Actions and the new-items setting of each resource type the role has a row for."""
        rows = RolePermission.objects.filter(role=self._role).order_by("resource_type")
        return {
            resource_type: (permissions, auto_grant)
            for resource_type, permissions, auto_grant in rows.values_list(
                "resource_type", "permissions", "auto_grant_new_entities"
            )
        }

    @staticmethod
    def _default_action_changes(
        rows: Mapping[str, tuple[int, bool]], default_actions: Mapping[str, int] | None
    ) -> Iterable[_DefaultActionsChange]:
        if default_actions is None:
            return
        # The map is the whole of the Default Actions: a type it leaves out has none.
        left_out = dict.fromkeys(rows, _NO_ACTIONS)
        for resource_type, after in {**left_out, **default_actions}.items():
            before, _ = rows.get(resource_type, (_NO_ACTIONS, _AUTO_GRANT_BY_DEFAULT))
            if after != before:
                yield _DefaultActionsChange(resource_type, before, after)

    @staticmethod
    def _auto_grant_changes(
        rows: Mapping[str, tuple[int, bool]], auto_grant: Mapping[str, bool]
    ) -> Iterable[_AutoGrantChange]:
        for resource_type, enabled in auto_grant.items():
            _, stored = rows.get(resource_type, (_NO_ACTIONS, _AUTO_GRANT_BY_DEFAULT))
            if enabled != stored:
                yield _AutoGrantChange(resource_type, enabled)

    def _rule_changes(
        self, rules: Sequence["EntityRuleChange"], targets: Mapping[tuple[str, int], Model]
    ) -> Iterable[_OwnRuleChange]:
        stored = self._rule_masks(rules)
        for rule in rules:
            before = stored[rule.kind].get(rule.entity_id)
            if rule.mask != before:
                item = targets[rule.kind.code, rule.entity_id]
                yield _OwnRuleChange(
                    kind=rule.kind,
                    entity_id=rule.entity_id,
                    name=getattr(item, rule.kind.name_field),
                    before=before,
                    after=rule.mask,
                )
        yield from self._rules_removed_inside(rules, targets)

    def _rules_removed_inside(
        self, rules: Sequence["EntityRuleChange"], targets: Mapping[tuple[str, int], Model]
    ) -> Iterator[_OwnRuleChange]:
        """The removals of the role's rules inside each folder whose removal takes them along.

        One query per such folder. An item the save names itself keeps that change; an
        item inside two such folders is removed once, with the first of them.
        """
        named = {(rule.kind, rule.entity_id) for rule in rules}
        for rule in rules:
            if not rule.include_inside:
                continue
            folder = targets[rule.kind.code, rule.entity_id]
            reset_folder = _ResetFolder(folder.pk, getattr(folder, rule.kind.name_field))
            for entity_id, before, viewable in self._rules_inside(rule.kind, folder):
                if (rule.kind, entity_id) in named:
                    continue
                named.add((rule.kind, entity_id))
                yield _OwnRuleChange(
                    kind=rule.kind,
                    entity_id=entity_id,
                    name="",
                    before=before,
                    after=None,
                    inside_folder=reset_folder,
                    hidden=not viewable,
                )

    def _rules_inside(
        self, kind: EntityPermissionKind, folder: Model
    ) -> list[tuple[int, int, bool]]:
        """The role's rules on the stored items inside `folder`: the item's id, the rule's
        mask, and whether the saver can view the item."""
        item_id = f"{kind.link_field}_id"
        inside = kind.model._default_manager.filter(
            kind.org_scope_q(self._role.org_id), kind._inside_q(folder)
        )
        viewable = self._saver.accessible(kind).filter(pk=OuterRef(item_id))
        return list(
            kind.rule_model.objects.filter(
                role=self._role, **{f"{item_id}__in": inside.values("pk")}
            )
            .annotate(saver_can_view=Exists(viewable))
            .order_by(item_id)
            .values_list(item_id, "permissions", "saver_can_view")
        )

    def _rule_masks(
        self, rules: Sequence["EntityRuleChange"]
    ) -> dict[EntityPermissionKind, dict[int, int]]:
        """The stored rules of the role on the items named, by kind and item id."""
        entity_ids = defaultdict(list)
        for rule in rules:
            entity_ids[rule.kind].append(rule.entity_id)
        return {
            kind: dict(
                kind.rule_model.objects.filter(
                    role=self._role, **{f"{kind.link_field}_id__in": ids_of_kind}
                ).values_list(f"{kind.link_field}_id", "permissions")
            )
            for kind, ids_of_kind in entity_ids.items()
        }


class _AccessDiffWriter:
    """Writes a diff into a role's rows, each row in place.

    A `RolePermission` row is never deleted: a type left with no Default Actions keeps
    its row, and with it the new-items setting. Writing the computed mask
    (`allowed_permissions`) is not done here.
    """

    def __init__(self, role: Role):
        self._role = role

    def write(self, diff: _AccessDiff) -> None:
        self._upsert_rows(
            "permissions", {change.resource_type: change.after for change in diff.default_actions}
        )
        self._upsert_rows(
            "auto_grant_new_entities",
            {change.resource_type: change.enabled for change in diff.auto_grant},
        )
        rules_by_kind = defaultdict(list)
        for change in diff.rules:
            rules_by_kind[change.kind].append(change)
        for kind, changes in rules_by_kind.items():
            self._write_rules(kind, changes)

    def _upsert_rows(self, field: str, value_by_resource_type: Mapping[str, object]) -> None:
        """Set one field on the rows of the given types; a type without a row gets one."""
        RolePermission.objects.bulk_create(
            [
                RolePermission(role=self._role, resource_type=resource_type, **{field: value})
                for resource_type, value in value_by_resource_type.items()
            ],
            update_conflicts=True,
            unique_fields=_ROW_KEY,
            update_fields=[field],
        )

    def _write_rules(self, kind: EntityPermissionKind, changes: Sequence[_OwnRuleChange]) -> None:
        item_id = f"{kind.link_field}_id"
        kind.rule_model.objects.bulk_create(
            [
                kind.rule_model(
                    role=self._role, permissions=change.after, **{item_id: change.entity_id}
                )
                for change in changes
                if change.after is not None
            ],
            update_conflicts=True,
            unique_fields=["role", kind.link_field],
            update_fields=["permissions"],
        )
        removed_ids = [change.entity_id for change in changes if change.after is None]
        if removed_ids:
            removed = kind.rule_model.objects.filter(
                role=self._role, **{f"{item_id}__in": removed_ids}
            )
            # One DELETE that names the items, nothing read first. A plain `delete()` would
            # read every rule to send `post_delete`, whose recompute of the computed mask
            # this editor already does itself; nothing points at a rule, so no cascade is
            # skipped either.
            removed._raw_delete(removed.db)
