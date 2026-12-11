"""The escalation ceiling: `EffectivePermissions.covers` decides whether every requested
bit is within the caller's, for both role authoring and role assignment.

Bits that are not actions of their resource (a stale `agents: 66` carries USE, which is
an action of `flows` and `secrets` only) are ignored on both sides -- comparing them once
broke Org Admin assigning Viewer.
"""

import pytest

from rbac.access.effective import EffectivePermissions
from rbac.models.enums import Permission, ResourceType

ROLES = ResourceType.ROLES.value
FLOWS = ResourceType.FLOWS.value
AGENTS = ResourceType.AGENTS.value
READ, UPDATE, DELETE, CREATE, USE, LIST = (
    int(Permission.READ),
    int(Permission.UPDATE),
    int(Permission.DELETE),
    int(Permission.CREATE),
    int(Permission.USE),
    int(Permission.LIST),
)


@pytest.mark.parametrize(
    ("held", "requested", "covered"),
    [
        ({ROLES: READ | UPDATE}, {ROLES: READ}, True),
        ({ROLES: READ}, {ROLES: READ | DELETE}, False),
        ({ROLES: READ}, {FLOWS: READ}, False),
        ({ROLES: READ}, {FLOWS: 0}, True),
        ({ROLES: READ, FLOWS: READ}, {ROLES: READ, FLOWS: READ | CREATE}, False),
        ({AGENTS: 31}, {AGENTS: READ | USE}, True),
        ({AGENTS: USE | LIST}, {AGENTS: READ}, False),
        ({FLOWS: 31}, {FLOWS: READ | USE}, False),
        ({FLOWS: READ | USE}, {FLOWS: READ | USE}, True),
    ],
    ids=[
        "subset",
        "one-extra-bit",
        "unheld-resource",
        "zero-on-unheld-resource",
        "one-resource-over-ceiling",
        "ungrantable-request-bit-ignored",
        "ungrantable-held-bits-grant-nothing",
        "flows-use-not-held",
        "flows-use-held",
    ],
)
def test_covers(held, requested, covered):
    caller = EffectivePermissions(is_superadmin=False, role=None, by_resource=held)

    assert caller.covers(requested) is covered


def test_superadmin_covers_everything():
    superadmin = EffectivePermissions(is_superadmin=True, role=None, by_resource={})

    assert superadmin.covers({ROLES: 15, FLOWS: 31})
