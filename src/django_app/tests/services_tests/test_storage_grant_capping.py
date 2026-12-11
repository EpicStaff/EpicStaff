"""Limiting imported or copied grant flags to what the actor may hand out (pure rules)."""

import pytest
from rbac.access.effective import EffectivePermissions
from rbac.models.enums import Permission, ResourceType

from tables.models.graph_models import (
    FileExtractorNode,
    PythonNode,
)
from tables.services.storage_grants.actor import GrantActor
from tables.services.storage_grants.capping import cap_grant_data

FLAGS = ("storage_grant_read", "storage_grant_write", "storage_grant_delete")


def _actor(files: int) -> GrantActor:
    permissions = EffectivePermissions(
        is_superadmin=False, role=None, by_resource={ResourceType.FILES.value: files}
    )
    return GrantActor(lambda: permissions)


EVERYTHING = _actor(
    Permission.READ | Permission.CREATE | Permission.UPDATE | Permission.DELETE
)
READ_ONLY = _actor(Permission.READ)
NOTHING = _actor(0)


def _cap(data, actor, model=PythonNode):
    return cap_grant_data(data, actor, model=model)


# Missing boxes, retired switches, classification slots and plain lowering are pinned through
# import and version restore (import_export_tests, graph_versioning_tests); these are the
# rules no endpoint test reaches.
@pytest.mark.parametrize(
    ("data", "actor", "expected"),
    [
        pytest.param(
            dict.fromkeys(FLAGS),
            READ_ONLY,
            (True, False, False),
            id="null-becomes-what-the-actor-holds",
        ),
        pytest.param(
            {"storage_grant_write": False},
            EVERYTHING,
            (True, False, True),
            id="a-flag-that-is-present-is-not-read-as-ticked",
        ),
        pytest.param(dict.fromkeys(FLAGS, True), None, (False, False, False), id="no-actor"),
        pytest.param(dict.fromkeys(FLAGS, "true"), NOTHING, (False, False, False), id="string-true"),
        pytest.param(dict.fromkeys(FLAGS, 1), NOTHING, (False, False, False), id="integer-one"),
        pytest.param(
            {"use_storage": "false", **dict.fromkeys(FLAGS, True)},
            EVERYTHING,
            (False, False, False),
            id="retired-switch-off-as-a-string",
        ),
    ],
)
def test_a_slot_is_limited_to_what_the_actor_may_hand_out(data, actor, expected):
    capped = _cap(data, actor)

    assert tuple(capped[name] for name in FLAGS) == expected
    assert "use_storage" not in capped


def test_a_file_node_has_no_grant_flags_to_cap():
    data = {"node_name": "reader", "use_storage": False}

    assert _cap(data, EVERYTHING, model=FileExtractorNode) == data
