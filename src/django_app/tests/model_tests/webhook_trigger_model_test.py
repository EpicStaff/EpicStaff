"""`WebhookTrigger` database rules the API tests do not reach.

Among live triggers still answering on the old one-segment URL (`legacy_path_route`),
`path` is unique across organizations, because that URL names no trigger; a binned
trigger holds no path. `public_id`, the first URL segment, is generated per trigger
and unique.
"""

import pytest
from django.db import IntegrityError, transaction

from tables.models.webhook_models import WebhookTrigger


@pytest.fixture
def other_org(db):
    from rbac.models import Organization

    return Organization.objects.create(name="Other Organization For Webhook Test")


def _creating_raises_integrity_error(org, path, **fields) -> bool:
    try:
        with transaction.atomic():
            WebhookTrigger.objects.create(org=org, path=path, **fields)
    except IntegrityError:
        return True
    return False


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("first_legacy", "first_binned", "same_org", "second_legacy", "refused"),
    [
        (False, True, True, False, False),
        (True, False, False, True, True),
        (True, False, False, False, False),
        (True, True, False, True, False),
    ],
    ids=[
        "binned-frees-its-path",
        "two-live-legacy-across-orgs",
        "legacy-and-new-across-orgs",
        "binned-legacy-frees-the-old-url",
    ],
)
def test_path_uniqueness(
    default_org, other_org, first_legacy, first_binned, same_org, second_legacy, refused
):
    first = WebhookTrigger.objects.create(org=default_org, path="taken", legacy_path_route=first_legacy)
    if first_binned:
        first.delete()

    second_org = default_org if same_org else other_org
    assert _creating_raises_integrity_error(second_org, "taken", legacy_path_route=second_legacy) is refused


@pytest.mark.django_db
def test_each_trigger_gets_its_own_public_id_and_cannot_take_another(default_org, other_org):
    first = WebhookTrigger.objects.create(org=default_org, path="same-path")
    second = WebhookTrigger.objects.create(org=other_org, path="same-path")

    assert first.public_id is not None and second.public_id is not None
    assert first.public_id != second.public_id
    assert _creating_raises_integrity_error(default_org, "other-path", public_id=first.public_id)
