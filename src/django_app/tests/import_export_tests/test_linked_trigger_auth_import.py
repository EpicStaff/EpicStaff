"""The edge cases of a webhook trigger's auth in an imported file: its kind, and its secret.

The trigger gets an auth only together with a secret. What decides the secret for every
entity that links one is tested in `test_linked_secret_names_transfer.py`.
"""

import pytest

from rbac.models.enums import Permission
from tables.models import WebhookTrigger
from tables.models.webhook_models import WebhookTriggerAuth
from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.import_export_tests.linked_secret_sites import (  # noqa: F401  -- fixtures
    LINKED_NAME,
    TELEGRAM_AUTH_SITE,
    WEBHOOK_AUTH_SITE,
    importer,
    linkable_secret,
)
from tests.import_export_tests.secret_marker_sites import SECRETS_USE_CREATE, import_flow
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("server_without_public_https")]


def _file_with_auth(org, **auth) -> dict:
    """The flow file of a trigger of `org` whose entry holds exactly `auth`."""
    export_data = WEBHOOK_AUTH_SITE.file(org)
    entry = WEBHOOK_AUTH_SITE.entry(export_data)
    for key in WEBHOOK_AUTH_SITE.keys:
        entry.pop(key, None)
    entry.update(auth)
    return export_data


def _assert_trigger_without_auth(org) -> None:
    trigger = WebhookTrigger.objects.get(org=org)
    assert not WebhookTriggerAuth.objects.filter(trigger=trigger).exists()


@pytest.mark.parametrize(
    "trigger_site", [WEBHOOK_AUTH_SITE, TELEGRAM_AUTH_SITE], ids=lambda s: s.id
)
def test_an_importer_who_may_not_read_secrets_is_not_told_that_the_secret_s_value_is_unsuitable(
    importer, acme, beta, trigger_site
):
    """The precise reason would tell that a secret of that name exists, and about its value."""
    export_data = trigger_site.file(beta, linkable_secret(beta))
    linkable_secret(acme, value="too-short")

    response = import_flow(importer(Permission.USE | Permission.CREATE), export_data)

    assert response.status_code == 200, response.content
    assert response.data["missing_secrets"] == [trigger_site.missing("not_found")]
    _assert_trigger_without_auth(acme)


@pytest.mark.parametrize("kind", [{"auth_kind": None}, {}], ids=["null", "missing"])
def test_a_named_secret_without_a_kind_makes_a_webhook_auth(importer, acme, beta, kind):
    secret = linkable_secret(acme)
    export_data = _file_with_auth(beta, auth_secret_name=LINKED_NAME, **kind)

    response = import_flow(importer(SECRETS_USE_CREATE), export_data)

    assert response.status_code == 200, response.content
    auth = WebhookTriggerAuth.objects.get(trigger__org=acme)
    assert (auth.kind, auth.secret_id) == ("webhook", secret.pk)


def test_a_kind_without_a_named_secret_makes_no_auth(importer, acme, beta):
    export_data = _file_with_auth(beta, auth_kind="telegram", auth_secret_name=None)

    response = import_flow(importer(SECRETS_USE_CREATE), export_data)

    assert response.status_code == 200, response.content
    assert response.data["missing_secrets"] == []
    _assert_trigger_without_auth(acme)


def test_an_empty_secret_name_is_reported_and_makes_no_auth(importer, acme, beta):
    export_data = _file_with_auth(beta, auth_kind="webhook", auth_secret_name="")

    response = import_flow(importer(SECRETS_USE_CREATE), export_data)

    assert response.status_code == 200, response.content
    assert response.data["missing_secrets"] == [WEBHOOK_AUTH_SITE.missing("invalid_name", "")]
    _assert_trigger_without_auth(acme)
