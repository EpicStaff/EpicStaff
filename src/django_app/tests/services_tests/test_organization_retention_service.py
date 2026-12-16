import pytest
from src.shared.models import UserAction
from src.shared.retention import DataType, RetentionPolicy, RetentionRule

from rbac.governance.organization_retention import (
    OrganizationRetentionService,
    effective_retention_days_for_org,
)
from rbac.models import OrganizationConfig

from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


@pytest.fixture(autouse=True)
def retention_policy(settings):
    settings.RETENTION_POLICY = RetentionPolicy(
        rules={
            DataType.SESSIONS: RetentionRule(default_days=30, max_days=90),
            DataType.CONVERSATIONS: RetentionRule(default_days=0, max_days=None),
            DataType.AUDIT: RetentionRule(default_days=365, max_days=None, min_days=90),
        }
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("stored_config", "data_type", "expected_days"),
    [
        (None, DataType.SESSIONS, 30),
        ({}, DataType.AUDIT, 365),
        ({"retention_conversations_days": 180}, DataType.CONVERSATIONS, 180),
        ({"retention_sessions_days": 365}, DataType.SESSIONS, 90),
        ({"retention_audit_days": 30}, DataType.AUDIT, 90),
        ({"audit_retention_days": 30}, DataType.AUDIT, 365),
    ],
    ids=[
        "no-config-row-default",
        "no-choice-default",
        "choice-within-bounds",
        "choice-capped",
        "choice-floored",
        "audit-visibility-setting-ignored",
    ],
)
def test_effective_retention_days_for_org(acme, stored_config, data_type, expected_days):
    if stored_config is not None:
        OrganizationConfig.objects.create(org=acme, **stored_config)

    assert effective_retention_days_for_org(acme.id, data_type) == expected_days


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("stored_timezone", "sent_timezone", "expect_audit"),
    [
        (None, "Europe/Kyiv", True),
        ("Europe/Kyiv", None, True),
        ("Europe/Kyiv", "Asia/Tokyo", True),
        ("Europe/Kyiv", "Europe/Kyiv", False),
        (None, None, False),
    ],
    ids=["set", "reset", "switch", "same-value", "null-over-null"],
)
def test_timezone_change_is_audited_and_resending_it_is_not(
    mocker, superadmin, acme, stored_timezone, sent_timezone, expect_audit
):
    OrganizationConfig.objects.create(org=acme, retention_timezone=stored_timezone)
    recorder = mocker.patch("user_audit.recorder.record_user_action")

    config = OrganizationRetentionService().update_retention(
        superadmin, acme.id, {"timezone": sent_timezone}
    )

    assert config.retention_timezone == sent_timezone
    assert config.retention_updated_at is not None
    assert config.retention_updated_by_id == superadmin.id
    if expect_audit:
        recorder.assert_called_once_with(action=UserAction.UPDATED, org_id=acme.id, target=acme)
    else:
        recorder.assert_not_called()
