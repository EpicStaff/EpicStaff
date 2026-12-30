"""An exported `OpenAIRealtimeConfig` imports whatever its models are: old files carry names
that are not offered any more. The created config keeps them and says it needs review.
"""

import pytest

from import_export.constants import IMPORT_VERSION
from import_export.enums import EntityType
from realtime.models import OpenAIRealtimeConfig

RETIRED_MODEL_NAME = "gpt-4o-realtime-preview-2024-12-17"


def _review_reasons(client, config):
    response = client.get(f"/api/openai-realtime-configs/{config.id}/")
    assert response.status_code == 200, response.data
    assert response.data["needs_review"] is True
    return response.data["review_reasons"]


@pytest.mark.django_db
def test_import_keeps_a_voice_model_that_is_not_offered(import_service, auth_client, default_org):
    export_data = {
        "main_entity": EntityType.OPENAI_REALTIME_CONFIG,
        "version": IMPORT_VERSION,
        EntityType.OPENAI_REALTIME_CONFIG: [
            {
                "id": 7,
                "custom_name": "old voice",
                "model_name": RETIRED_MODEL_NAME,
                "transcription_model_name": None,
            }
        ],
    }

    id_mapper, _ = import_service.import_data(export_data, EntityType.OPENAI_REALTIME_CONFIG)

    [created_id] = id_mapper.get_created_ids(EntityType.OPENAI_REALTIME_CONFIG)
    config = OpenAIRealtimeConfig.objects.get(id=created_id)
    assert (config.org_id, config.custom_name, config.model_name) == (
        default_org.id,
        "old voice",
        RETIRED_MODEL_NAME,
    )
    assert _review_reasons(auth_client, config) == [
        f"Voice model '{RETIRED_MODEL_NAME}' is not available."
    ]


@pytest.mark.django_db
def test_import_keeps_a_transcription_model_a_voice_session_does_not_support(
    import_service, auth_client
):
    # Older exports may hold any transcription model; the realtime payload drops it instead.
    export_data = {
        "main_entity": EntityType.OPENAI_REALTIME_CONFIG,
        "version": IMPORT_VERSION,
        EntityType.OPENAI_REALTIME_CONFIG: [
            {
                "id": 8,
                "custom_name": "diarizing voice",
                "model_name": "gpt-realtime-1.5",
                "transcription_model_name": "gpt-4o-transcribe-diarize",
            }
        ],
    }

    id_mapper, _ = import_service.import_data(export_data, EntityType.OPENAI_REALTIME_CONFIG)

    [created_id] = id_mapper.get_created_ids(EntityType.OPENAI_REALTIME_CONFIG)
    config = OpenAIRealtimeConfig.objects.get(id=created_id)
    assert config.transcription_model_name == "gpt-4o-transcribe-diarize"
    assert _review_reasons(auth_client, config) == [
        "Transcription model 'gpt-4o-transcribe-diarize' is not available."
    ]
