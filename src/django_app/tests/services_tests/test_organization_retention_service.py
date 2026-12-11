import pytest
from src.shared.retention import DataType, RetentionPolicy, RetentionRule

from rbac.governance.organization_retention import effective_retention_days_for_org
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
