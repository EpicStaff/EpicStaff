from types import SimpleNamespace

import pytest

from rbac.access.gates import BaseRbacPermission
from rbac.models.enums import Permission


class RecordingGate(BaseRbacPermission):
    def __init__(self):
        self.authorized_with = []

    def _authorize(self, request, view, resource_type, required) -> bool:
        self.authorized_with.append(required)
        return True


class StubViewWithEmptyMap:
    rbac_resource_type = "agents"
    rbac_action_map = {}

    def __init__(self, action):
        self.action = action


class StubViewWithoutMap:
    rbac_resource_type = "agents"

    def __init__(self, action):
        self.action = action


REGULAR_REQUEST = SimpleNamespace(user=SimpleNamespace(is_superadmin=False))


@pytest.mark.parametrize(
    "action", ["list", "retrieve", "create", "update", "partial_update", "destroy"]
)
def test_empty_action_map_denies_every_standard_action(action):
    gate = RecordingGate()

    granted = gate.has_permission(REGULAR_REQUEST, StubViewWithEmptyMap(action))

    assert granted is False
    assert gate.authorized_with == []


def test_view_without_action_map_uses_default_map():
    gate = RecordingGate()

    granted = gate.has_permission(REGULAR_REQUEST, StubViewWithoutMap("destroy"))

    assert granted is True
    assert gate.authorized_with == [Permission.DELETE]
