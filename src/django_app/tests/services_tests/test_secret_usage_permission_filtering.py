"""Row-level readability of secret usage: a trigger auth is visible to a flows reader
only through a live flow node in the caller's org, and a hidden one is never named."""

import pytest
from django.utils import timezone

from rbac.access.effective import EffectivePermissions
from rbac.models import Organization
from rbac.models.enums import Permission
from tables.models.graph_models import Graph, WebhookTriggerNode
from tables.models.python_models import PythonCode
from tables.models.webhook_models import (
    WebhookTrigger,
    WebhookTriggerAuth,
    WebhookTriggerAuthKind,
)
from tables.services.secrets import secret_service, secret_usage_service

pytestmark = pytest.mark.django_db


@pytest.fixture
def secret(default_org):
    return secret_service.create(text="trigger-auth-secret", org=default_org, name="HOOK_KEY")


def _trigger_with_auth(org, path, secret):
    trigger = WebhookTrigger.objects.create(path=path, org=org)
    WebhookTriggerAuth.objects.create(
        trigger=trigger, kind=WebhookTriggerAuthKind.WEBHOOK, secret=secret
    )
    return trigger


@pytest.fixture
def orphan_trigger(default_org, secret):
    """A trigger with auth that no flow node and no channel references."""
    return _trigger_with_auth(default_org, "orphan", secret)


@pytest.fixture
def referenced_trigger(default_org, secret):
    """A trigger with auth that a live flow node references."""
    trigger = _trigger_with_auth(default_org, "referenced", secret)
    WebhookTriggerNode.objects.create(
        node_name="n",
        graph=Graph.objects.create(name="g", org=default_org),
        webhook_trigger=trigger,
        python_code=PythonCode.objects.create(code=""),
    )
    return trigger


def _effective(*, readable_types):
    """An EffectivePermissions granting READ on exactly these resource types."""
    return EffectivePermissions(
        is_superadmin=False,
        role=None,
        by_resource={resource_type: int(Permission.READ) for resource_type in readable_types},
    )


def _soft_delete_the_node(default_org):
    WebhookTriggerNode.all_objects.update(active=False, soft_deleted_at=timezone.now())


def _move_the_flow_to_another_org(default_org):
    Graph.objects.filter(name="g").update(org=Organization.objects.create(name="other"))


@pytest.mark.parametrize(
    "trigger_fixture, change, readable_types, expected",
    [
        pytest.param("orphan_trigger", None, {"flows"}, (0, 1), id="orphan-hidden-from-flows"),
        pytest.param("referenced_trigger", None, {"flows"}, (1, 0), id="referenced-readable-by-flows"),
        pytest.param(
            "referenced_trigger", _soft_delete_the_node, {"flows"}, (0, 1), id="soft-deleted-node-grants-nothing"
        ),
        pytest.param(
            "referenced_trigger",
            _move_the_flow_to_another_org,
            {"flows"},
            (0, 1),
            id="node-in-another-org-grants-nothing",
        ),
        pytest.param("orphan_trigger", None, {"llm_configs"}, (1, 0), id="llm-configs-reads-any-trigger"),
        pytest.param("orphan_trigger", None, {"tools"}, (0, 1), id="unrelated-type-reads-nothing"),
        pytest.param(
            "referenced_trigger", None, {"tools"}, (0, 1), id="referenced-hidden-without-a-flow-to-view"
        ),
    ],
)
def test_trigger_auth_usage_is_readable_only_through_a_route_the_caller_holds(
    request, default_org, secret, trigger_fixture, change, readable_types, expected
):
    request.getfixturevalue(trigger_fixture)
    if change is not None:
        change(default_org)

    counts = secret_usage_service.counts(
        org_id=default_org.id,
        effective=_effective(readable_types=readable_types),
        secret_ids={secret.pk},
    )[secret.pk]

    assert (counts.readable, counts.hidden) == expected


def test_summary_does_not_name_an_orphaned_trigger_to_flows_reader(
    default_org, secret, orphan_trigger
):
    result = secret_usage_service.summary(
        secret=secret, effective=_effective(readable_types={"flows"})
    )

    names = [
        item.get("name")
        for category in result["categories"]
        for item in category["items"]
    ]
    assert "orphan" not in names
    assert result["hidden_total"] == 1


def test_summary_readable_total_matches_counts(
    default_org, secret, llm_config, referenced_trigger
):
    """The listed-item count and the readable key count must not drift apart."""
    llm_config.api_key_secret = secret
    llm_config.save(update_fields=["api_key_secret"])
    effective = _effective(readable_types={"llm_configs", "flows"})

    summary = secret_usage_service.summary(secret=secret, effective=effective)
    counts = secret_usage_service.count_for(secret=secret, effective=effective)

    assert summary["readable_total"] == counts.readable == 2
