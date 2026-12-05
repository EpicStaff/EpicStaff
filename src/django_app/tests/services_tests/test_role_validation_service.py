import pytest

from rbac.models.enums import Permission
from rbac.exceptions import FormValidationError
from rbac.validation.role import RoleValidationService


@pytest.fixture
def validator():
    return RoleValidationService()


def test_validate_create_happy_path(validator):
    cleaned = validator.validate_create(
        {
            "org_id": 10,
            "name": "  Billing Manager ",
            "description": "manage billing",
            "permissions": [{"resource_type": "secrets", "actions": ["read", "use"]}],
        }
    )
    assert cleaned["org_id"] == 10
    assert cleaned["name"] == "Billing Manager"  # trimmed
    assert cleaned["permissions"] == [
        {
            "resource_type": "secrets",
            "bitmask": int(Permission.READ | Permission.USE),
        }
    ]


def test_validate_create_empty_permissions_allowed(validator):
    cleaned = validator.validate_create({"org_id": 10, "name": "No Access"})
    assert cleaned["permissions"] == []


def test_validate_update_partial_only_present_keys(validator):
    cleaned = validator.validate_update({"description": "new desc"})
    assert cleaned == {"description": "new desc"}


def test_granting_org_read_update_still_allowed(validator):
    cleaned = validator.validate_create(
        {
            "org_id": 10,
            "name": "Org Manager",
            "permissions": [
                {"resource_type": "organizations", "actions": ["read", "update"]}
            ],
        }
    )
    assert cleaned["permissions"] == [
        {
            "resource_type": "organizations",
            "bitmask": int(Permission.READ | Permission.UPDATE),
        }
    ]


def _create(**fields):
    return lambda validator: validator.validate_create({"org_id": 10, "name": "Bad", **fields})


@pytest.mark.parametrize(
    ("call", "field_fragment", "reason_fragment"),
    [
        (_create(name="Org Admin"), "name", None),
        (_create(name="editor"), "name", None),
        (lambda validator: validator.validate_update({"name": "Viewer"}), "name", None),
        (_create(name="   "), "name", None),
        (lambda validator: validator.validate_create({"name": "X"}), "org_id", None),
        # secrets has no "export" among its applicable actions.
        (_create(permissions=[{"resource_type": "secrets", "actions": ["export"]}]), "secrets", None),
        (_create(permissions=[{"resource_type": "nope", "actions": ["read"]}]), "resource_type", None),
        # Two entries for one resource_type would hit the (role, resource_type) unique
        # constraint at write time: a 400 here instead of a 500 there.
        (
            _create(permissions=[{"resource_type": "secrets", "actions": ["read"]},
                                 {"resource_type": "secrets", "actions": ["use"]}]),
            "permissions[1].resource_type", None,
        ),
        (
            lambda validator: validator.validate_update({"permissions": [
                {"resource_type": "flows", "actions": ["read"]},
                {"resource_type": "flows", "actions": ["create"]},
            ]}),
            "resource_type", None,
        ),
        # organizations.create is platform-level (superadmin-only), never grantable.
        (_create(permissions=[{"resource_type": "organizations", "actions": ["create"]}]), None, "platform"),
    ],
    ids=[
        "reserved-name", "reserved-display-name", "reserved-name-on-update", "blank-name", "no-org", "inapplicable-action",
        "unknown-resource", "duplicate-resource", "duplicate-resource-on-update", "platform-action",
    ],
)
def test_invalid_role_is_rejected_naming_the_field(validator, call, field_fragment, reason_fragment):
    with pytest.raises(FormValidationError) as exc:
        call(validator)

    if field_fragment:
        assert any(field_fragment in error["field"] for error in exc.value.errors), exc.value.errors
    if reason_fragment:
        assert reason_fragment in " ".join(error["reason"] for error in exc.value.errors).lower()


def test_granting_flows_use_is_accepted(validator):
    cleaned = validator.validate_create(
        {
            "org_id": 10,
            "name": "Flow Runner",
            "permissions": [{"resource_type": "flows", "actions": ["read", "use"]}],
        }
    )
    assert cleaned["permissions"] == [
        {"resource_type": "flows", "bitmask": int(Permission.READ | Permission.USE)}
    ]


def test_granting_use_on_agents_is_rejected(validator):
    with pytest.raises(FormValidationError) as exc:
        validator.validate_create(
            {
                "org_id": 10,
                "name": "Bad Agent User",
                "permissions": [{"resource_type": "agents", "actions": ["use"]}],
            }
        )
    assert any("agents" in e["field"] for e in exc.value.errors)


def test_run_is_not_an_action_code(validator):
    with pytest.raises(FormValidationError) as exc:
        validator.validate_create(
            {
                "org_id": 10,
                "name": "Old Runner",
                "permissions": [{"resource_type": "flows", "actions": ["read", "run"]}],
            }
        )
    assert any("flows" in e["field"] for e in exc.value.errors)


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


def test_create_without_the_new_inputs_cleans_them_to_nothing(validator):
    cleaned = validator.validate_create({"org_id": 10, "name": "Support"})

    assert cleaned["auto_grant_new_entities"] == {}
    assert cleaned["entity_permission_changes"] == []


def _rule_change(**fields):
    change = {"entity_kind": "flow", "entity_id": 7, "actions": ["read"], **fields}
    return {"entity_permission_changes": [change]}


_CHECKBOX_AS_TEXT = {
    "permissions": [
        {"resource_type": "flows", "actions": ["read"], "auto_grant_new_entities": "no"}
    ]
}
_FIRST_CHANGE = "entity_permission_changes[0]"


@pytest.mark.parametrize(
    ("payload", "field", "reason"),
    [
        (_CHECKBOX_AS_TEXT, "permissions[0].auto_grant_new_entities", "Must be true or false."),
        ({"entity_permission_changes": {}}, "entity_permission_changes", "Must be a list."),
        ({"entity_permission_changes": ["flow"]}, _FIRST_CHANGE, "Must be an object."),
        (_rule_change(entity_kind="crew"), f"{_FIRST_CHANGE}.entity_kind", "Unknown entity kind."),
        (_rule_change(entity_kind=["flow"]), f"{_FIRST_CHANGE}.entity_kind", "Unknown entity kind."),
        (_rule_change(entity_id="7"), f"{_FIRST_CHANGE}.entity_id", "Must be an integer."),
        (_rule_change(entity_id=True), f"{_FIRST_CHANGE}.entity_id", "Must be an integer."),
        (_rule_change(entity_id=7.5), f"{_FIRST_CHANGE}.entity_id", "Must be an integer."),
        (_rule_change(actions="read"), f"{_FIRST_CHANGE}.actions", "Must be a list or null."),
        (_rule_change(actions=["read", "run"]), f"{_FIRST_CHANGE}.actions", "Unknown actions ['run']."),
        (_rule_change(actions=[["read"]]), f"{_FIRST_CHANGE}.actions", "Unknown actions [['read']]."),
    ],
    ids=[
        "checkbox-not-a-boolean", "changes-not-a-list", "change-not-an-object", "unknown-kind",
        "kind-not-text", "id-as-text", "id-as-boolean", "id-as-fraction", "actions-not-a-list",
        "unknown-action", "action-not-text",
    ],
)
def test_malformed_checkbox_or_rule_change_is_rejected(validator, payload, field, reason):
    with pytest.raises(FormValidationError) as exc:
        validator.validate_update(payload)

    assert [(error["field"], error["reason"]) for error in exc.value.errors] == [(field, reason)]


def test_rule_change_without_actions_is_rejected(validator):
    """Leaving `actions` out must not read as "remove the rule": that is `null`, said on purpose."""
    with pytest.raises(FormValidationError) as exc:
        validator.validate_update(
            {"entity_permission_changes": [{"entity_kind": "flow", "entity_id": 7}]}
        )

    assert [(error["field"], error["reason"]) for error in exc.value.errors] == [
        ("entity_permission_changes[0].actions", "This field is required.")
    ]


@pytest.mark.parametrize("count, accepted", [(5000, True), (5001, False)])
def test_a_save_lists_at_most_5000_rule_changes(validator, count, accepted):
    change = {"entity_kind": "flow", "entity_id": 7, "actions": ["read"]}
    data = {"entity_permission_changes": [change] * count}

    if accepted:
        assert len(validator.validate_update(data)["entity_permission_changes"]) == count
        return
    with pytest.raises(FormValidationError) as refusal:
        validator.validate_update(data)
    assert refusal.value.errors == [
        {
            "field": "entity_permission_changes",
            "value": count,
            "reason": "List at most 5000 changes in one save.",
        }
    ]
