"""When an item's actions are its own: the one comparison with what it inherits.

A leaf module, so the save (`_editor_rules`), the file tree (`_file_rules`) and the role
editor's rows (`_role_access_rows`) all import the same definition.
"""


def _differs_from_inherited(actions: int, inherited: int, *, holdable: int) -> bool:
    """Return whether an item's actions differ from what it inherits, within what it can hold.

    The one test of an own rule: a role save keeps a rule on an item only where this
    holds, and the role editor calls an item's rule "own" only then.

    Args:
        inherited: What the item gets without a rule: the permissions for new items, or for a file
            or folder what the folder above it passes on.
        holdable: The actions a rule on the item may hold (`_rule_actions_on`).
    """
    return bool((actions ^ inherited) & holdable)
