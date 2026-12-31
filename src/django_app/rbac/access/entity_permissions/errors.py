"""The refusal of an action on items, naming the ones the caller may be told about.

Most refusals name only items the caller can view and say only that others exist, never
how many. A refusal of a reference (`EntityReferenceGuard`) also names an item the caller
cannot view, without its id: a reference to it shows its name anyway. Every refusal names
at most `NAMED_DENIED_LIMIT` items and counts the viewable rest.
"""

from collections.abc import Sequence
from dataclasses import asdict, dataclass

from django.db.models import Model
from rest_framework.exceptions import PermissionDenied

from rbac.access.bitmask import bitmask_to_actions
from rbac.access.catalog import applicable_actions_for
from rbac.access.entity_permissions._wording import _action_label, _item_noun
from rbac.access.entity_permissions.kinds import EntityPermissionKind
from rbac.models.enums import Permission

# A refusal names at most this many items: "… and N more" for the rest the caller can view,
# "some items you don't have access to" for the others, never with their number.
NAMED_DENIED_LIMIT = 20

# The code of View, the first action `_denied_entities` names on an item.
_VIEW_ACTION_CODE = "read"


@dataclass(frozen=True)
class DeniedEntity:
    """One item the caller was refused an action on, as the refusal names it.

    Attributes:
        entity_type: Code of the item's kind (`EntityPermissionKind.code`).
        id: Primary key of the item; None for an item the caller cannot view (only a
            refused reference names one; it shows its name, as the reference does).
        name: The item's name as shown to people.
        action: Code of the refused action.
    """

    entity_type: str
    id: int | None
    name: str
    action: str


class _DenialWording:
    """Says in words which items an action was refused on.

    Written for a person and for an MCP client alike: every sentence names the action
    and the items, so the reader knows what was refused without reading the item list.
    """

    def __init__(
        self,
        denied: Sequence[DeniedEntity],
        has_hidden_denied_entities: bool,
        more_denied_count: int = 0,
    ):
        self._denied = denied
        self._has_hidden_denied_entities = has_hidden_denied_entities
        self._more_denied_count = more_denied_count

    def text(self) -> str:
        sentences = [
            self._sentence_about(action, entity_type, names)
            for (action, entity_type), names in self._names_by_action_and_type().items()
        ]
        return " ".join([*sentences, *self._sentences_about_unnamed_items()])

    def _sentences_about_unnamed_items(self) -> list[str]:
        """Say which refused items are not named: how many past the limit, then that hidden ones exist."""
        sentences = []
        if self._more_denied_count:
            sentences.append(f"… and {self._more_denied_count} more.")
        if self._has_hidden_denied_entities:
            sentences.append(self._sentence_about_hidden_items())
        return sentences

    def _names_by_action_and_type(self) -> dict[tuple[str, str], list[str]]:
        names: dict[tuple[str, str], list[str]] = {}
        for entity in self._denied:
            names.setdefault((entity.action, entity.entity_type), []).append(entity.name)
        return names

    @staticmethod
    def _sentence_about(action: str, entity_type: str, names: list[str]) -> str:
        action_label = _action_label(action)
        refusal = f"You can't {action_label.lower()}"
        item_noun = _item_noun(entity_type)
        quoted_names = ", ".join(f'"{name}"' for name in names)
        if len(names) == 1:
            return (
                f"{refusal} the {item_noun} {quoted_names}: "
                f"your role does not have {action_label} on it."
            )
        return f"{refusal} {len(names)} {item_noun}s: {quoted_names}."

    def _sentence_about_hidden_items(self) -> str:
        if self._denied:
            return "It also affects some items you don't have access to."
        return "You can't do this: it affects some items you don't have access to."


def _denied_entities(
    kind: EntityPermissionKind,
    entity_id: int,
    name: str | None,
    missing: int,
    *,
    item: Model | None = None,
) -> list[DeniedEntity]:
    """Return one entry per action refused on one item, in catalog order.

    The one place that says which refused actions are named, for every refusal about
    items: the actions in `missing` that an own rule may hold, on `item` when it is
    given and else on some item of the kind. Any other bit is refused all the same and
    named nowhere: Create on a flow is held for the whole type, Create on a file is
    asked of its folder, and a bit that is no action of the kind's resource type has
    no code. An item refused View is one the caller cannot view: it is named, as a
    reference to it shows its name, and its id is left out.

    Args:
        name: The item's name; None only for an item that is never named to anybody.
        missing: The refused actions, as a bit mask.
        item: The refused item, with the kind's `_rule_item_fields` loaded.
    """
    holdable = kind._actions_a_rule_may_hold if item is None else kind._rule_actions_on(item)
    named = missing & int(holdable)
    action_codes = bitmask_to_actions(named, applicable=applicable_actions_for(kind.resource_type))
    shown_id = None if missing & int(Permission.READ) else entity_id
    return [
        DeniedEntity(entity_type=kind.code, id=shown_id, name=name, action=action_code)
        for action_code in action_codes
    ]


def _item_keys(denied: Sequence[DeniedEntity]) -> list[tuple]:
    """Return one key per entry, the same for every entry of one item.

    An item named with its id is keyed by it. One named without it (the caller cannot
    view it) is keyed by its position: `_denied_entities` names an item's actions side by
    side, View first, and leaves the id out exactly when View is refused, so an entry
    without an id starts a new item when it names View or follows another item. Two
    hidden items of one kind and name are then two items.
    """
    keys: list[tuple] = []
    hidden_items = 0
    previous = None
    for entity in denied:
        if entity.id is not None:
            keys.append((entity.entity_type, entity.id, entity.name))
        else:
            same_item_as_previous = (
                previous is not None
                and previous.id is None
                and (previous.entity_type, previous.name) == (entity.entity_type, entity.name)
            )
            if entity.action == _VIEW_ACTION_CODE or not same_item_as_previous:
                hidden_items += 1
            keys.append((entity.entity_type, None, hidden_items))
        previous = entity
    return keys


def _within_named_limit(denied: Sequence[DeniedEntity]) -> tuple[list[DeniedEntity], int, bool]:
    """Keep the entries of the first `NAMED_DENIED_LIMIT` items and tell what was left out.

    The one cap of every refusal about items. An item refused several actions has one
    entry per action and counts once. A left-out item named without its id is one the
    caller cannot view: it is hidden, never "more", and never counted.

    Returns:
        (the entries kept, in their order; how many viewable items were left out;
        whether a hidden one was).
    """
    keys = _item_keys(denied)
    items = list(dict.fromkeys(keys))
    named_items = set(items[:NAMED_DENIED_LIMIT])
    left_out = items[NAMED_DENIED_LIMIT:]
    viewable_left_out = sum(1 for _, entity_id, _ in left_out if entity_id is not None)
    named = [entity for entity, key in zip(denied, keys, strict=True) if key in named_items]
    return named, viewable_left_out, viewable_left_out < len(left_out)


def _denial_body(
    denied: Sequence[DeniedEntity], has_hidden_denied_entities: bool, more_denied_count: int = 0
) -> dict:
    """Return the `context` of every refusal about items: the error item carries these keys."""
    return {
        "denied_entities": [asdict(entity) for entity in denied],
        "has_hidden_denied_entities": has_hidden_denied_entities,
        "more_denied_count": more_denied_count,
    }


class EntityPermissionDeniedError(PermissionDenied):
    """The caller's role lacks an action on the items (403).

    The error's `detail` is one readable sentence per action and kind; its `context`
    holds `denied_entities`, `has_hidden_denied_entities` and `more_denied_count`. An
    item the caller cannot view is usually not named: the caller answers it as a
    missing one, or tells only that such items exist, in `has_hidden_denied_entities`
    (role ceiling, storage), never how many. The one exception is a refused reference
    (`EntityReferenceGuard`): it names such an item by name with a null id, as the
    referring item shows that name anyway.

    Args:
        denied: The refused items to name. Only the first `NAMED_DENIED_LIMIT` items are
            named; the others are counted in `more_denied_count`, or set
            `has_hidden_denied_entities` when named without their id.
        has_hidden_denied_entities: Whether more items were refused that the caller
            cannot view; told as "some items you don't have access to".
        more_denied_count: How many more items were refused that the caller can view
            but `denied` does not hold; told as "… and N more".
    """

    default_code = "entity_permission_denied"

    def __init__(
        self,
        *,
        denied: list[DeniedEntity],
        has_hidden_denied_entities: bool = False,
        more_denied_count: int = 0,
    ):
        named, more_left_out, has_hidden_left_out = _within_named_limit(denied)
        more_denied_count += more_left_out
        has_hidden_denied_entities = has_hidden_denied_entities or has_hidden_left_out
        # With nothing to name, the message is the plain refusal, never an empty one.
        super().__init__(
            detail=self._wording(named, has_hidden_denied_entities, more_denied_count) or None
        )
        self.context = _denial_body(named, has_hidden_denied_entities, more_denied_count)

    def _wording(
        self,
        denied: Sequence[DeniedEntity],
        has_hidden_denied_entities: bool,
        more_denied_count: int,
    ) -> str:
        return _DenialWording(denied, has_hidden_denied_entities, more_denied_count).text()


class _CopyReferenceWording:
    """Says which referenced items keep a copy from being made: `Can't copy: this flow uses
    the agent "Accountant", which you can't access.`"""

    def __init__(
        self,
        copied_kind_code: str,
        denied: Sequence[DeniedEntity],
        has_hidden_denied_entities: bool,
        more_denied_count: int,
    ):
        self._copied_kind_code = copied_kind_code
        self._denied = denied
        self._unnamed_items = _DenialWording(denied, has_hidden_denied_entities, more_denied_count)

    def text(self) -> str:
        # An item refused several actions is one item to the reader.
        items = list(
            dict.fromkeys(
                f'the {_item_noun(entity.entity_type)} "{entity.name}"' for entity in self._denied
            )
        )
        used = items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"
        refusal = (
            f"Can't copy: this {_item_noun(self._copied_kind_code)} uses {used}, "
            "which you can't access."
        )
        return " ".join([refusal, *self._unnamed_items._sentences_about_unnamed_items()])


class _CopyReferenceDeniedError(EntityPermissionDeniedError):
    """A copy refused because it would reference items the copier may not reference (403).

    The `context` is every refusal's (`denied_entities`, `has_hidden_denied_entities`,
    `more_denied_count`); only the detail says it is the copy that was refused.

    Args:
        copied_kind_code: Code of the kind of item being copied.
    """

    def __init__(self, *, copied_kind_code: str, denied: list[DeniedEntity]):
        self._copied_kind_code = copied_kind_code
        super().__init__(denied=denied)

    def _wording(
        self,
        denied: Sequence[DeniedEntity],
        has_hidden_denied_entities: bool,
        more_denied_count: int,
    ) -> str:
        return _CopyReferenceWording(
            self._copied_kind_code, denied, has_hidden_denied_entities, more_denied_count
        ).text()
