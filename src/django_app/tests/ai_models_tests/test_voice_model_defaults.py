"""A voice config created without naming a model must get one the catalog offers."""

from datetime import date

import pytest
from realtime.models import (
    ElevenLabsRealtimeConfig,
    GeminiRealtimeConfig,
    OpenAIRealtimeConfig,
)

from tests.ai_models_tests.factories import freeze_catalog_today


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("model", "field", "provider", "default_key", "models_key"),
    [
        (OpenAIRealtimeConfig, "model_name", "openai", "default_model", "models"),
        (
            OpenAIRealtimeConfig,
            "transcription_model_name",
            "openai",
            "default_transcription_model",
            "transcription_models",
        ),
        (ElevenLabsRealtimeConfig, "model_name", "elevenlabs", "default_model", "models"),
        (GeminiRealtimeConfig, "model_name", "gemini", "default_model", "models"),
    ],
    ids=["openai", "openai-transcription", "elevenlabs", "gemini"],
)
def test_the_field_default_is_the_catalog_default_and_is_offered(
    auth_client, monkeypatch, model, field, provider, default_key, models_key
):
    freeze_catalog_today(monkeypatch, date(2026, 12, 30))
    field_default = model._meta.get_field(field).default

    response = auth_client.get("/api/realtime-models/")

    assert response.status_code == 200, response.content
    listed = response.json()[provider]
    assert listed[default_key] == field_default
    assert field_default in [offered["name"] for offered in listed[models_key]]
