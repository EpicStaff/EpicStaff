"""The words people read for a kind of item and for an action.

One owner for both, so the refusal of an action and the lines of a role's change never
name the same item or the same action differently.
"""

from functools import reduce
from operator import or_

from rbac.access.catalog import ACTION_METADATA
from rbac.models.enums import Permission

# Each action the catalog draws, as its bit and the name people see, in catalog order.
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
