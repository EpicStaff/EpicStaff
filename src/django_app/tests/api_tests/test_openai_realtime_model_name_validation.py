"""`OpenAIRealtimeConfig.model_name` is free text over the API, as for ElevenLabs and
Gemini: with the deprecated model registry gone, no name is checked against a list.
"""

import pytest
from django.urls import reverse

from tables.models.realtime_models import OpenAIRealtimeConfig

UNLISTED_MODEL_NAME = "gpt-realtime-future"


@pytest.mark.django_db
def test_create_stores_a_model_name_no_list_knows(auth_client, default_org):
    response = auth_client.post(
        reverse("openairealtimeconfig-list"),
        {"custom_name": "cfg", "model_name": UNLISTED_MODEL_NAME},
        format="json",
    )

    assert response.status_code == 201, response.data
    assert OpenAIRealtimeConfig.objects.get(id=response.data["id"]).model_name == UNLISTED_MODEL_NAME


@pytest.mark.django_db
def test_update_stores_a_model_name_no_list_knows(auth_client, default_org):
    config = OpenAIRealtimeConfig.objects.create(
        org=default_org, custom_name="cfg", model_name="gpt-realtime-1.5"
    )

    response = auth_client.patch(
        reverse("openairealtimeconfig-detail", args=[config.pk]),
        {"model_name": UNLISTED_MODEL_NAME},
        format="json",
    )

    assert response.status_code == 200, response.data
    config.refresh_from_db()
    assert config.model_name == UNLISTED_MODEL_NAME
