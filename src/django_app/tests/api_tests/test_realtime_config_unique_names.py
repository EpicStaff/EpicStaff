"""Realtime/voice provider configs: custom_name is unique per organization and per
provider table (case-sensitive). A duplicate is a clean 400 on `custom_name`, not a
DB IntegrityError.

The three providers share one validator, so each provider pins its wiring once and
the validator's rules run on OpenAI only."""

import pytest

from tables.models.realtime_models import (
    ElevenLabsRealtimeConfig,
    GeminiRealtimeConfig,
    OpenAIRealtimeConfig,
)
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.error_envelope import details_by_attr

pytestmark = pytest.mark.django_db

PROVIDERS = [
    pytest.param(OpenAIRealtimeConfig, "openai-realtime-configs", id="openai"),
    pytest.param(ElevenLabsRealtimeConfig, "elevenlabs-realtime-configs", id="elevenlabs"),
    pytest.param(GeminiRealtimeConfig, "gemini-realtime-configs", id="gemini"),
]

OPENAI_ROUTE = "openai-realtime-configs"


@pytest.fixture
def acme_client(client_as, admin_acme, acme):
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return client


def _refused_on_custom_name(response):
    return response.status_code == 400 and "custom_name" in details_by_attr(response.data)


@pytest.mark.parametrize("model, route", PROVIDERS)
def test_duplicate_name_in_the_same_org_is_refused(acme_client, acme, model, route):
    model.objects.create(custom_name="dup", org=acme)

    response = acme_client.post(f"/api/{route}/", {"custom_name": "dup"}, format="json")

    assert _refused_on_custom_name(response), response.data
    assert model.objects.filter(org=acme, custom_name="dup").count() == 1


@pytest.mark.parametrize(
    "existing_model, existing_org",
    [(OpenAIRealtimeConfig, "beta"), (GeminiRealtimeConfig, "acme")],
    ids=["another-org", "another-provider-table"],
)
def test_same_name_elsewhere_is_allowed(request, acme_client, existing_model, existing_org):
    existing_model.objects.create(custom_name="dup", org=request.getfixturevalue(existing_org))

    response = acme_client.post(f"/api/{OPENAI_ROUTE}/", {"custom_name": "dup"}, format="json")

    assert response.status_code == 201, response.data
    assert response.data["custom_name"] == "dup"


@pytest.mark.parametrize(
    "other_name, own_name, method, body, expected_status, stored_name",
    [
        ("taken", "mine", "patch", {"custom_name": "taken"}, 400, "mine"),
        # A config that already shares its name (from before the rule) may be fixed
        # or edited, but not saved under the duplicated name again.
        ("dup", "dup", "put", {"custom_name": "dup"}, 400, "dup"),
        ("dup", "dup", "put", {"custom_name": "unique"}, 200, "unique"),
        ("dup", "dup", "patch", {"voice_recognition_prompt": "hello"}, 200, "dup"),
    ],
    ids=[
        "rename-to-taken",
        "put-keeping-a-duplicate",
        "put-to-a-free-name",
        "patch-other-field-of-a-duplicate",
    ],
)
def test_update_checks_the_name_against_the_other_configs(
    acme_client, acme, other_name, own_name, method, body, expected_status, stored_name
):
    OpenAIRealtimeConfig.objects.create(custom_name=other_name, org=acme)
    config = OpenAIRealtimeConfig.objects.create(custom_name=own_name, org=acme)

    response = getattr(acme_client, method)(
        f"/api/{OPENAI_ROUTE}/{config.pk}/", body, format="json"
    )

    assert response.status_code == expected_status, response.data
    if expected_status == 400:
        assert _refused_on_custom_name(response)
    config.refresh_from_db()
    assert config.custom_name == stored_name
