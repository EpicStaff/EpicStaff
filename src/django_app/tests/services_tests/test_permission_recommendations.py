"""Invariants for the permission recommendation map.

These are the reason the map lives on the backend: a hand-maintained list of
`(resource, action)` pairs drifts silently from the catalog, and nothing on the
frontend can catch it. The catalog endpoint test pins that every grantable action
is a key; these pin what the role editor would offer to grant.
"""

import pytest

from rbac.access.catalog import (
    RECOMMENDED_WITH,
    RESOURCE_TYPE_METADATA,
    recommended_with_for,
)

GRANTABLE = {
    (entry["code"], action)
    for entry in RESOURCE_TYPE_METADATA
    for action in entry["applicable_actions"]
}
PLATFORM_ONLY = {
    (entry["code"], action)
    for entry in RESOURCE_TYPE_METADATA
    for action in entry["platform_actions"]
}


def test_every_rule_recommends_only_other_grantable_org_permissions():
    for resource, by_action in RECOMMENDED_WITH.items():
        for action, targets in by_action.items():
            pair = (resource, action)
            assert pair in GRANTABLE, f"{resource}:{action} is not a grantable permission"
            assert pair not in targets, f"{resource}:{action} recommends itself"
            for target in targets:
                assert target in GRANTABLE - PLATFORM_ONLY, (
                    f"{resource}:{action} recommends {target[0]}:{target[1]}, "
                    "which an org role cannot be granted"
                )


@pytest.mark.parametrize("authoring_action", ["create", "update"])
def test_authoring_covers_what_read_needs(authoring_action):
    """Creating or editing a resource needs at least the context reading it
    needs. This is the invariant `flows:create` originally violated."""
    for entry in RESOURCE_TYPE_METADATA:
        resource = entry["code"]
        actions = entry["applicable_actions"]
        if authoring_action not in actions or "read" not in actions:
            continue
        by_action = RECOMMENDED_WITH.get(resource, {})
        expected = {(resource, "read"), *by_action.get("read", ())}
        actual = set(by_action.get(authoring_action, ()))
        assert expected <= actual, (
            f"{resource}:{authoring_action} is missing "
            f"{sorted(expected - actual)}, which {resource}:read recommends"
        )


def test_accessor_returns_the_wire_shape_the_role_editor_reads():
    flows = recommended_with_for("flows")

    assert flows["delete"] == [{"resource_type": "flows", "action": "read"}]
    assert flows["use"] == [{"resource_type": "flows", "action": "read"}]
