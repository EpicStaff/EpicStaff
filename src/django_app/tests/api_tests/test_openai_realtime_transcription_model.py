"""The OpenAI voice config's transcription model must be an OpenAI transcription model of
the model catalog."""

import pytest
from tables.models.realtime_models import OpenAIRealtimeConfig

from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.error_envelope import details_by_attr

pytestmark = pytest.mark.django_db

CONFIGS = "/api/openai-realtime-configs/"


@pytest.fixture
def client(org_client_as, admin_acme, acme):
    return org_client_as(admin_acme, acme)


def _create(client, transcription_model_name):
    # model_name is checked against the realtime registry; leave it at its default.
    return client.post(
        CONFIGS,
        {"custom_name": "voice", "transcription_model_name": transcription_model_name},
        format="json",
    )


@pytest.mark.parametrize(
    ("name", "expected_status"),
    [("gpt-4o-transcribe", 201), (None, 201), ("gpt-4o", 400), ("whisper-imaginary", 400)],
    ids=["catalog-transcription-model", "none", "non-transcription-model", "unknown-name"],
)
def test_only_catalog_transcription_models_or_none_are_accepted(client, name, expected_status):
    response = _create(client, name)

    assert response.status_code == expected_status, response.data
    if expected_status == 201:
        stored = OpenAIRealtimeConfig.objects.get(id=response.data["id"])
        assert stored.transcription_model_name == name
    else:
        assert list(details_by_attr(response.data)) == ["transcription_model_name"]
        assert not OpenAIRealtimeConfig.objects.filter(custom_name="voice").exists()


def test_a_stored_name_left_unchanged_still_saves(client, acme):
    config = OpenAIRealtimeConfig.objects.create(
        custom_name="old", org=acme, transcription_model_name="whisper-legacy"
    )

    response = client.patch(
        f"{CONFIGS}{config.id}/",
        {"custom_name": "new", "transcription_model_name": "whisper-legacy"},
        format="json",
    )

    assert response.status_code == 200, response.data
    config.refresh_from_db()
    assert (config.custom_name, config.transcription_model_name) == ("new", "whisper-legacy")
