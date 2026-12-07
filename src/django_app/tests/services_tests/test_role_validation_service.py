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
        (_create(permissions=[{"resource_type": "secrets", "actions": ["export"]}]), "permissions[0].secrets.actions"),
        (_create(permissions=[{"resource_type": "agents", "actions": ["use"]}]), "permissions[0].agents.actions"),
        (_create(permissions=[{"resource_type": "flows", "actions": ["read", "run"]}]), "permissions[0].flows.actions"),
        (_create(permissions=[{"resource_type": "nope", "actions": ["read"]}]), "permissions[0].resource_type"),
        # Two entries for one resource_type would hit the (role, resource_type) unique
        # constraint at write time: a 400 here instead of a 500 there.
        (
            _create(permissions=[{"resource_type": "secrets", "actions": ["read"]},
                                 {"resource_type": "secrets", "actions": ["use"]}]),
            "permissions[1].resource_type",
        ),
        # organizations.create is platform-level (superadmin-only), never grantable.
        (
            _create(permissions=[{"resource_type": "organizations", "actions": ["create"]}]),
            "permissions[0].organizations.actions",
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

    assert field in [error["field"] for error in exc.value.errors], exc.value.errors
