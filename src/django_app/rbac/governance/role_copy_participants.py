"""Steps added to copying a role, for the authority an app stores on roles outside rbac.

rbac copies the access it stores itself (`RolePermissionEditor.copy_access`). An app that
gives roles authority rbac does not store registers a participant here at app load, so a
copied role carries that authority too and rbac never imports the app.
"""

from collections.abc import Callable
from typing import Protocol

from rbac.access.effective import EffectivePermissions
from rbac.models import Role

AfterCommitStep = Callable[[], None]


class RoleCopyParticipant(Protocol):
    """Copies the authority one app stores on roles from the source role to its copy."""

    def copy(
        self, *, actor, source: Role, role: Role, effective: EffectivePermissions
    ) -> AfterCommitStep:
        """Give `role` what `source` holds in this app, inside the copy's transaction.

        `effective` is the actor's permissions in `role`'s organization: nothing copied may
        go beyond it.

        Returns:
            The step to run once the copy has committed (the app's own audit lines).

        Raises:
            PermissionEscalationError: The copy would hold more than `effective` does.
        """
        ...


_participants: list[RoleCopyParticipant] = []


def register_role_copy_participant(participant: RoleCopyParticipant) -> None:
    """Add a participant every role copy runs."""
    if any(type(registered) is type(participant) for registered in _participants):
        raise ValueError(f"{type(participant).__name__} is already registered")
    _participants.append(participant)


def copy_with_role_copy_participants(
    *, actor, source: Role, role: Role, effective: EffectivePermissions
) -> list[AfterCommitStep]:
    """Run every registered participant on copying `source` into `role`.

    Call it inside the copy's transaction, after rbac's own access is copied; run the
    returned steps once that transaction has committed.

    Raises:
        PermissionEscalationError: A participant refused; the caller's transaction rolls
            the whole copy back.
    """
    return [
        participant.copy(actor=actor, source=source, role=role, effective=effective)
        for participant in _participants
    ]
