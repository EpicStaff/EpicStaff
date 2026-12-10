import pytest

from src.shared.envtools import Env
from src.shared.retention import (
    RETENTION_CHOICES,
    DataType,
    RetentionPolicy,
    RetentionRule,
    allowed_org_values,
    audit_tier,
    effective_retention_days,
    load_retention_policy,
)

VALID_ENVIRONMENT = {
    "RETENTION_SESSIONS_DAYS": "30",
    "RETENTION_SESSION_MAX_DAYS": "90",
    "RETENTION_CONVERSATIONS_DAYS": "0",
    "RETENTION_CONVERSATION_MAX_DAYS": "none",
    "RETENTION_AUDIT_DAYS": "365",
    "RETENTION_AUDIT_MAX_DAYS": "365",
}

MISSING = object()


def build_env(**overrides) -> Env:
    """An Env over VALID_ENVIRONMENT with overrides; MISSING drops a variable."""
    environment = {**VALID_ENVIRONMENT, **overrides}
    return Env({name: value for name, value in environment.items() if value is not MISSING})


def test_load_builds_one_rule_per_data_type():
    policy = load_retention_policy(build_env(RETENTION_AUDIT_MIN_DAYS="90"))

    assert policy == RetentionPolicy(
        rules={
            DataType.SESSIONS: RetentionRule(default_days=30, max_days=90),
            DataType.CONVERSATIONS: RetentionRule(default_days=0, max_days=None),
            DataType.AUDIT: RetentionRule(default_days=365, max_days=365, min_days=90),
        }
    )


@pytest.mark.parametrize(
    ("overrides", "rule"),
    [
        ({"RETENTION_SESSION_MAX_DAYS": MISSING}, RetentionRule(30, None)),
        ({"RETENTION_SESSION_MAX_DAYS": "None"}, RetentionRule(30, None)),
        ({"RETENTION_SESSIONS_DAYS": "90", "RETENTION_SESSION_MAX_DAYS": "90"}, RetentionRule(90, 90)),
    ],
    ids=["absent-cap-is-uncapped", "none-cap-is-uncapped", "default-equal-to-cap"],
)
def test_load_accepts_session_rule(overrides, rule):
    assert load_retention_policy(build_env(**overrides)).rules[DataType.SESSIONS] == rule


@pytest.mark.parametrize(
    ("default_days", "max_days", "min_days"),
    [("0", "none", "90"), ("90", "90", "90")],
    ids=["forever-default-with-floor", "floor-equals-default-and-cap"],
)
def test_load_accepts_consistent_audit_floor(default_days, max_days, min_days):
    environment = build_env(
        RETENTION_AUDIT_DAYS=default_days,
        RETENTION_AUDIT_MAX_DAYS=max_days,
        RETENTION_AUDIT_MIN_DAYS=min_days,
    )

    assert load_retention_policy(environment).rules[DataType.AUDIT].min_days == int(min_days)


@pytest.mark.parametrize(
    ("overrides", "variable"),
    [
        ({"RETENTION_AUDIT_DAYS": MISSING}, "RETENTION_AUDIT_DAYS"),
        ({"RETENTION_SESSIONS_DAYS": "45"}, "RETENTION_SESSIONS_DAYS"),
        ({"RETENTION_AUDIT_MAX_DAYS": "400"}, "RETENTION_AUDIT_MAX_DAYS"),
        ({"RETENTION_SESSIONS_DAYS": "thirty"}, "RETENTION_SESSIONS_DAYS"),
        ({"RETENTION_SESSIONS_DAYS": "365"}, "RETENTION_SESSIONS_DAYS"),
        ({"RETENTION_AUDIT_DAYS": "0"}, "RETENTION_AUDIT_DAYS"),
        ({"RETENTION_SESSION_MAX_DAYS": "0"}, "RETENTION_SESSION_MAX_DAYS"),
        ({"RETENTION_AUDIT_MIN_DAYS": "45"}, "RETENTION_AUDIT_MIN_DAYS"),
        (
            {"RETENTION_AUDIT_DAYS": "180", "RETENTION_AUDIT_MAX_DAYS": "180", "RETENTION_AUDIT_MIN_DAYS": "365"},
            "RETENTION_AUDIT_MIN_DAYS",
        ),
        (
            {"RETENTION_AUDIT_DAYS": "30", "RETENTION_AUDIT_MAX_DAYS": "none", "RETENTION_AUDIT_MIN_DAYS": "90"},
            "RETENTION_AUDIT_DAYS",
        ),
    ],
    ids=[
        "missing-default",
        "default-outside-choices",
        "cap-outside-choices",
        "non-integer",
        "default-above-cap",
        "unlimited-default-with-cap",
        "zero-cap",
        "floor-outside-choices",
        "floor-above-cap",
        "default-below-floor",
    ],
)
def test_load_refuses_inconsistent_environment_naming_the_variable(overrides, variable):
    with pytest.raises(ValueError, match=f"^{variable}"):
        load_retention_policy(build_env(**overrides))


@pytest.mark.parametrize(
    ("org_days", "rule", "expected"),
    [
        (None, RetentionRule(30, None), 30),
        (0, RetentionRule(30, None), 0),
        (365, RetentionRule(30, 90), 90),
        (0, RetentionRule(30, 90), 90),
        (30, RetentionRule(365, None, min_days=90), 90),
        (0, RetentionRule(365, None, min_days=90), 0),
        (180, RetentionRule(365, None, min_days=90), 180),
    ],
    ids=[
        "empty-inherits-default",
        "forever-uncapped",
        "above-cap-clamped",
        "forever-clamped-to-cap",
        "below-floor-raised",
        "forever-above-floor",
        "above-floor-kept",
    ],
)
def test_effective_retention_days(org_days, rule, expected):
    assert effective_retention_days(org_days, rule) == expected


@pytest.mark.parametrize(
    ("rule", "expected"),
    [
        (RetentionRule(30, None), (0, 30, 90, 180, 365)),
        (RetentionRule(30, 90), (30, 90)),
        (RetentionRule(365, None, min_days=90), (0, 90, 180, 365)),
        (RetentionRule(90, 180, min_days=90), (90, 180)),
    ],
    ids=["uncapped", "capped", "floor", "floor-and-cap"],
)
def test_allowed_org_values(rule, expected):
    assert allowed_org_values(rule) == expected


def test_audit_tier_names_used_in_audit_index_names():
    assert [audit_tier(days) for days in RETENTION_CHOICES] == ["unlimited", "30d", "90d", "180d", "365d"]
