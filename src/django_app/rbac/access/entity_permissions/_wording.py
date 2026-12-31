"""The words people read for a kind of item, for a permission and for the role's permissions
for new items.

One owner for all of them, so the refusal of a permission and the lines of a role's change
never name the same item or the same permission differently.
"""

from collections.abc import Mapping
from functools import reduce
from operator import or_
from typing import NamedTuple

from rbac.access.catalog import ACTION_METADATA
from rbac.models.enums import Permission, ResourceType


class _FutureRowWords(NamedTuple):
    """How people read the role's permissions for new items of one resource type.

    Attributes:
        noun: The item, as in "Future flow permissions".
        reset_to: What an item reset to no rule of its own follows, as in "reset to ...".
    """

    noun: str
    reset_to: str


def _flat_row_words(noun: str) -> _FutureRowWords:
    return _FutureRowWords(noun, f"the future {noun} permissions")


# Per resource type with items. A resource type without items has no such row: it is
# read under its own name.
_FUTURE_ROW_WORDS: Mapping[str, _FutureRowWords] = {
    ResourceType.FLOWS: _flat_row_words("flow"),
    ResourceType.AGENTS: _flat_row_words("agent"),
    ResourceType.TOOLS: _flat_row_words("tool"),
    ResourceType.KNOWLEDGE_SOURCES: _flat_row_words("knowledge source"),
    ResourceType.SECRETS: _flat_row_words("secret"),
    # A file or folder inside a folder inherits from that folder first.
    ResourceType.FILES: _FutureRowWords("file and folder", "what it inherits"),
}

# Each permission the catalog draws, as its bit and the name people see, in catalog order.
_ACTIONS: tuple[tuple[int, str], ...] = tuple(
    (entry["bit"], entry["label"]) for entry in ACTION_METADATA
)
_ACTIONS_WITH_A_LABEL = reduce(or_, (bit for bit, _ in _ACTIONS))
_ACTION_LABELS_BY_CODE = {entry["code"]: entry["label"] for entry in ACTION_METADATA}


def _item_noun(kind_code: str) -> str:
    """Return what one item of a kind is called inside a sentence: "flow", "python tool"."""
    # A kind's code is its singular name in snake case.
    return kind_code.replace("_", " ")


def _action_label(action_code: str) -> str:
    """Return the name people see for the action with this code: "Edit" for "update"."""
    return _ACTION_LABELS_BY_CODE[action_code]


def _action_labels(mask: int) -> list[str]:
    """Return the names people see for the actions in `mask`, in catalog order.

    An action the catalog does not draw comes last, under its code.
    """
    without_a_label = Permission(mask & ~_ACTIONS_WITH_A_LABEL)
    return [
        *(label for bit, label in _ACTIONS if mask & bit),
        *(action.name.capitalize() for action in without_a_label),
    ]
