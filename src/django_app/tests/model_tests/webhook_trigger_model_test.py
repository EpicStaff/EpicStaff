"""`WebhookTrigger` (`tables/models/webhook_models.py`):

1. `get_active_config()` must return `None` — not raise `DoesNotExist` — when
   `provider_type` is set but the corresponding child config row (ngrok /
   direct) hasn't been created yet. This is reachable any time
   `provider_type` is stamped before the child row exists, e.g. mid-way
   through the configure-webhook flow.

2. `path` is unique among an organization's live triggers, whatever the
   provider: the URL carries the trigger's own public id, so two organizations
   may share a path. Among live triggers that still answer on the old
   one-segment URL (`legacy_path_route`), `path` is unique across
   organizations, because that URL names no trigger.

3. `public_id`, the first segment of the URL, is generated for every trigger,
   unique, and kept through the recycle bin.
"""

import pytest
from django.db import IntegrityError, transaction

from tables.models.webhook_models import (
    DirectWebhookConfig,
    NgrokWebhookConfig,
    ProviderType,
    WebhookTrigger,
)
from tables.services.secrets import secret_service


@pytest.fixture
def other_org(db):
    from rbac.models import Organization

    return Organization.objects.create(name="Other Organization For Webhook Test")


@pytest.mark.parametrize(
    ("provider_type", "make_config"),
    [
        (ProviderType.NGROK, None),
        (ProviderType.DIRECT, None),
        (None, None),
        (
            ProviderType.NGROK,
            lambda trigger, org: NgrokWebhookConfig.objects.create(
                name="cfg", auth_token_secret=secret_service.create(text="tok", org=org, name="cfg-secret"), trigger=trigger
            ),
        ),
        (ProviderType.DIRECT, lambda trigger, org: DirectWebhookConfig.objects.create(trigger=trigger)),
    ],
    ids=["ngrok-without-config-yet", "direct-without-config-yet", "no-provider", "ngrok-config", "direct-config"],
)
@pytest.mark.django_db
def test_active_config_is_the_providers_config_or_none_until_it_exists(default_org, provider_type, make_config):
    """Reachable mid-way through the configure-webhook flow: provider stamped, config not yet created."""
    trigger = WebhookTrigger.objects.create(path="hook", provider_type=provider_type, org=default_org)
    config = make_config(trigger, default_org) if make_config else None

    assert trigger.get_active_config() == config


def _create_trigger(org, path, **fields):
    return WebhookTrigger.objects.create(org=org, path=path, **fields)


def _creating_raises_integrity_error(org, path, **fields) -> bool:
    try:
        with transaction.atomic():
            _create_trigger(org, path, **fields)
    except IntegrityError:
        return True
    return False


@pytest.mark.django_db
class TestWebhookTriggerPathUniqueness:
    def test_two_orgs_may_hold_the_same_path(self, default_org, other_org):
        _create_trigger(default_org, "shared-path", provider_type=ProviderType.NGROK)

        assert not _creating_raises_integrity_error(
            other_org, "shared-path", provider_type=ProviderType.NGROK
        )

    @pytest.mark.parametrize(
        "second_provider", [ProviderType.NGROK, ProviderType.DIRECT], ids=["same", "other"]
    )
    def test_one_org_cannot_hold_a_path_twice_whatever_the_provider(
        self, default_org, second_provider
    ):
        _create_trigger(default_org, "dup-path", provider_type=ProviderType.NGROK)

        assert _creating_raises_integrity_error(
            default_org, "dup-path", provider_type=second_provider
        )

    def test_a_binned_trigger_does_not_hold_its_path(self, default_org):
        _create_trigger(default_org, "freed-path").delete()

        assert not _creating_raises_integrity_error(default_org, "freed-path")

    def test_two_live_legacy_triggers_cannot_share_a_path_across_orgs(
        self, default_org, other_org
    ):
        _create_trigger(default_org, "old-url", legacy_path_route=True)

        assert _creating_raises_integrity_error(other_org, "old-url", legacy_path_route=True)

    def test_a_legacy_trigger_and_a_new_one_may_share_a_path_across_orgs(
        self, default_org, other_org
    ):
        _create_trigger(default_org, "old-url-kept", legacy_path_route=True)

        assert not _creating_raises_integrity_error(other_org, "old-url-kept")

    def test_a_binned_legacy_trigger_does_not_hold_the_old_url(self, default_org, other_org):
        _create_trigger(default_org, "old-url-binned", legacy_path_route=True).delete()

        assert not _creating_raises_integrity_error(
            other_org, "old-url-binned", legacy_path_route=True
        )

    def test_a_new_trigger_does_not_answer_on_the_old_url(self, default_org):
        assert _create_trigger(default_org, "brand-new").legacy_path_route is False


@pytest.mark.django_db
class TestWebhookTriggerPublicId:
    def test_every_new_trigger_gets_its_own_public_id(self, default_org, other_org):
        first = _create_trigger(default_org, "first-id")
        second = _create_trigger(other_org, "first-id")

        assert first.public_id is not None and second.public_id is not None
        assert first.public_id != second.public_id

    def test_two_triggers_cannot_share_a_public_id(self, default_org):
        taken = _create_trigger(default_org, "holds-the-id")

        assert _creating_raises_integrity_error(
            default_org, "wants-the-id", public_id=taken.public_id
        )
