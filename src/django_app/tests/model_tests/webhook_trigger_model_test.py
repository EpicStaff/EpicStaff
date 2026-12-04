"""`WebhookTrigger` (`tables/models/webhook_models.py`):

1. `path` is unique among an organization's live triggers: the URL carries the
   trigger's own public id, so two organizations may share a path. Among live
   triggers that still answer on the old one-segment URL (`legacy_path_route`),
   `path` is unique across organizations, because that URL names no trigger.

2. `public_id`, the first segment of the URL, is generated for every trigger,
   unique, and kept through the recycle bin.
"""

import pytest
from django.db import IntegrityError, transaction

from tables.models.webhook_models import WebhookTrigger


@pytest.fixture
def other_org(db):
    from rbac.models import Organization

    return Organization.objects.create(name="Other Organization For Webhook Test")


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
        _create_trigger(default_org, "shared-path")

        assert not _creating_raises_integrity_error(
            other_org, "shared-path"
        )

    def test_one_org_cannot_hold_a_path_twice(self, default_org):
        _create_trigger(default_org, "dup-path")

        assert _creating_raises_integrity_error(default_org, "dup-path")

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
