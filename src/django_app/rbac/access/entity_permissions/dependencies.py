from dataclasses import dataclass

from rbac.models.enums import Permission

_NO_ACTIONS = Permission(0)


@dataclass(frozen=True)
class ActionDependencies:
    """The actions a set of actions cannot be saved without.

    Serves a role's permissions for new items and its own rules on single items alike. The only
    strict dependency is "every action requires View"; cross-type hints stay advisory
    in `RECOMMENDED_WITH`.

    Attributes:
        required_by_every_action: Actions every other action needs next to it.
        folder_exempt_actions: Actions a folder rule may hold on their own: a folder
            with Create only is a drop box, where a role uploads without seeing inside.
    """

    required_by_every_action: Permission = Permission.READ
    folder_exempt_actions: Permission = _NO_ACTIONS

    def violations(self, mask: int, *, is_folder_rule: bool = False) -> list[str]:
        """Return the action codes in `mask` that lack a required action.

        Empty when `mask` is valid; a mask of 0 ("no actions") always is.
        """
        if self.required_by_every_action in Permission(mask):
            return []
        exempt_actions = self.folder_exempt_actions if is_folder_rule else _NO_ACTIONS
        return [action.name.lower() for action in Permission(mask & ~int(exempt_actions))]
