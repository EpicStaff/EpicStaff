import pytest

from rbac.models.enums import Permission
from rbac.exceptions import FormValidationError
from rbac.validation.role import RoleValidationService


@pytest.fixture
def validator():
    return RoleValidationService()


@pytest.mark.parametrize(
    ("name", "permissions", "expected_name", "expected_permissions"),
    [
        (
            "  Billing Manager ",
            [{"resource_type": "secrets", "actions": ["read", "use"]}],
            "Billing Manager",
            [{"resource_type": "secrets", "bitmask": int(Permission.READ | Permission.USE)}],
        ),
        (
            "Org Manager",
            [{"resource_type": "organizations", "actions": ["read", "update"]}],
            "Org Manager",
            [{"resource_type": "organizations", "bitmask": int(Permission.READ | Permission.UPDATE)}],
        ),
        (
            "Flow Runner",
            [{"resource_type": "flows", "actions": ["read", "use"]}],
            "Flow Runner",
            [{"resource_type": "flows", "bitmask": int(Permission.READ | Permission.USE)}],
        ),
    ],
    ids=["trimmed-name", "org-read-update", "flows-use"],
)
def test_a_valid_role_is_stored_as_a_bitmask_per_resource(
    validator, name, permissions, expected_name, expected_permissions
):
    cleaned = validator.validate_create({"org_id": 10, "name": name, "permissions": permissions})

    assert cleaned["name"] == expected_name
    assert cleaned["permissions"] == expected_permissions


def _create(**fields):
    return lambda validator: validator.validate_create({"org_id": 10, "name": "Bad", **fields})


@pytest.mark.parametrize(
    ("call", "field"),
    [
        (_create(name="Org Admin"), "name"),
        (_create(name="editor"), "name"),
        (lambda validator: validator.validate_update({"name": "Viewer"}), "name"),
        # secrets has no "export" among its applicable actions.
        (_create(permissions=[{"resource_type": "secrets", "actions": ["export"]}]), "permissions.0.actions"),
        (_create(permissions=[{"resource_type": "agents", "actions": ["use"]}]), "permissions.0.actions"),
        (_create(permissions=[{"resource_type": "flows", "actions": ["read", "run"]}]), "permissions.0.actions"),
        (_create(permissions=[{"resource_type": "nope", "actions": ["read"]}]), "permissions.0.resource_type"),
        # Two entries for one resource_type would hit the (role, resource_type) unique
        # constraint at write time: a 400 here instead of a 500 there.
        (
            _create(permissions=[{"resource_type": "secrets", "actions": ["read"]},
                                 {"resource_type": "secrets", "actions": ["use"]}]),
            "permissions.1.resource_type",
        ),
        # organizations.create is platform-level (superadmin-only), never grantable.
        (
            _create(permissions=[{"resource_type": "organizations", "actions": ["create"]}]),
            "permissions.0.actions",
        ),
    ],
    ids=[
        "reserved-name", "reserved-display-name", "reserved-name-on-update", "inapplicable-action",
        "use-on-agents", "run-is-not-an-action", "unknown-resource", "duplicate-resource", "platform-action",
    ],
)
def test_invalid_role_is_rejected_naming_the_field(validator, call, field):
    with pytest.raises(FormValidationError) as exc:
        call(validator)

    assert field in exc.value.field_errors, exc.value.field_errors


# ---- the new-items checkbox and own rules on items ----


def test_checkbox_and_rule_changes_are_cleaned(validator):
    cleaned = validator.validate_update(
        {
            "permissions": [
                {"resource_type": "flows", "actions": ["read"], "auto_grant_new_entities": False},
                {"resource_type": "agents", "actions": [], "auto_grant_new_entities": True},
                {"resource_type": "secrets", "actions": ["read"]},
            ],
            "entity_permission_changes": [
                {"entity_kind": "flow", "entity_id": 7, "actions": ["read", "update"]},
                {"entity_kind": "secret", "entity_id": 8, "actions": []},
                {"entity_kind": "file", "entity_id": 9, "actions": None, "include_inside": True},
            ],
        }
    )

    assert cleaned == {
        "permissions": [
            {"resource_type": "flows", "bitmask": 2},
            {"resource_type": "secrets", "bitmask": 2},
        ],
        "auto_grant_new_entities": {"flows": False, "agents": True},
        "entity_permission_changes": [
            {"entity_kind": "flow", "entity_id": 7, "bitmask": 6, "include_inside": False},
            {"entity_kind": "secret", "entity_id": 8, "bitmask": 0, "include_inside": False},
            {"entity_kind": "file", "entity_id": 9, "bitmask": None, "include_inside": True},
        ],
    }


def test_rule_change_without_actions_is_rejected(validator):
    """Leaving `actions` out must not read as "remove the rule": that is `null`, said on purpose."""
    with pytest.raises(FormValidationError) as exc:
        validator.validate_update(
            {"entity_permission_changes": [{"entity_kind": "flow", "entity_id": 7}]}
        )

    assert list(exc.value.field_errors) == ["entity_permission_changes.0.actions"]


@pytest.mark.parametrize("count, accepted", [(5000, True), (5001, False)])
def test_a_save_lists_at_most_5000_rule_changes(validator, count, accepted):
    change = {"entity_kind": "flow", "entity_id": 7, "actions": ["read"]}
    data = {"entity_permission_changes": [change] * count}

    if accepted:
        assert len(validator.validate_update(data)["entity_permission_changes"]) == count
        return
    with pytest.raises(FormValidationError) as refusal:
        validator.validate_update(data)
    assert list(refusal.value.field_errors) == ["entity_permission_changes"]
