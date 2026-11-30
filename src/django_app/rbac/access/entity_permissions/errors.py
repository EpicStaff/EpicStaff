"""The refusal of an action on items the caller can view but may not act on."""

from collections.abc import Sequence
from dataclasses import asdict, dataclass

from rest_framework.exceptions import PermissionDenied

from rbac.access.catalog import ACTION_METADATA

_ACTION_LABELS = {entry["code"]: entry["label"] for entry in ACTION_METADATA}


@dataclass(frozen=True)
class DeniedEntity:
    """One item the caller can view and was refused an action on.

    Attributes:
        entity_type: Code of the item's kind (`EntityPermissionKind.code`).
        id: Primary key of the item.
        name: The item's name as shown to people.
        action: Code of the refused action.
    """

    entity_type: str
    id: int
    name: str
    action: str


class _DenialWording:
    """Says in words which items an action was refused on.

    Written for a person and for an MCP client alike: every sentence names the action
    and the items, so the reader knows what was refused without reading the item list.
    """

    def __init__(self, denied: Sequence[DeniedEntity], hidden_denied_count: int):
        self._denied = denied
        self._hidden_denied_count = hidden_denied_count

    def text(self) -> str:
        sentences = [
            self._sentence_about(action, entity_type, names)
            for (action, entity_type), names in self._names_by_action_and_type().items()
        ]
        if self._hidden_denied_count:
            sentences.append(self._sentence_about_hidden_items())
        return " ".join(sentences)

    def _names_by_action_and_type(self) -> dict[tuple[str, str], list[str]]:
        names: dict[tuple[str, str], list[str]] = {}
        for entity in self._denied:
            names.setdefault((entity.action, entity.entity_type), []).append(entity.name)
        return names

    @staticmethod
    def _sentence_about(action: str, entity_type: str, names: list[str]) -> str:
        action_label = _ACTION_LABELS[action]
        refusal = f"You can't {action_label.lower()}"
        # A kind's code is its singular name in snake case.
        item_noun = entity_type.replace("_", " ")
        quoted_names = ", ".join(f'"{name}"' for name in names)
        if len(names) == 1:
            return (
                f"{refusal} the {item_noun} {quoted_names}: "
                f"your role does not have {action_label} on it."
            )
        return f"{refusal} {len(names)} {item_noun}s: {quoted_names}."

    def _sentence_about_hidden_items(self) -> str:
        count = self._hidden_denied_count
        hidden_items = "1 item" if count == 1 else f"{count} items"
        opening = "It also affects" if self._denied else "You can't do this: it affects"
        return f"{opening} {hidden_items} you can't see."


class EntityPermissionDeniedError(PermissionDenied):
    """The caller can view the items but their role lacks the action on them (403).

    The response carries the envelope's `message` (one readable sentence per action
    and kind), `denied_entities` and `hidden_denied_count`. An item the caller cannot
    view is never named here: the caller answers it as a missing one, or counts it in
    `hidden_denied_count`.

    Args:
        denied: The refused items the caller can view.
        hidden_denied_count: How many more items were refused that the caller cannot
            view; only their number is told.
    """

    default_code = "entity_permission_denied"

    def __init__(self, *, denied: list[DeniedEntity], hidden_denied_count: int = 0):
        # With nothing to name, the message is the plain refusal, never an empty one.
        super().__init__(detail=_DenialWording(denied, hidden_denied_count).text() or None)
        self.extra_response_data = {
            "denied_entities": [asdict(entity) for entity in denied],
            "hidden_denied_count": hidden_denied_count,
        }
