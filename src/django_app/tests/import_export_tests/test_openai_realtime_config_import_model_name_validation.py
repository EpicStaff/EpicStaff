"""An exported `OpenAIRealtimeConfig` imports whatever its `model_name` is: the name is
free text, and old files carry names no list knows any more.
"""

import pytest

from tables.import_export.constants import IMPORT_VERSION
from tables.import_export.enums import EntityType
from realtime.models import OpenAIRealtimeConfig

RETIRED_MODEL_NAME = "gpt-4o-realtime-preview-2024-12-17"


@pytest.mark.django_db
def test_import_creates_a_config_whose_model_name_no_list_knows(import_service, default_org):
    export_data = {
        "main_entity": EntityType.OPENAI_REALTIME_CONFIG,
        "version": IMPORT_VERSION,
        EntityType.OPENAI_REALTIME_CONFIG: [
            {"id": 7, "custom_name": "old voice", "model_name": RETIRED_MODEL_NAME}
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


@pytest.mark.django_db
def test_import_keeps_a_transcription_model_a_voice_session_does_not_support(import_service):
    # Older exports may hold any transcription model; the realtime payload drops it instead.
    export_data = {
        "main_entity": EntityType.OPENAI_REALTIME_CONFIG,
        "version": IMPORT_VERSION,
        EntityType.OPENAI_REALTIME_CONFIG: [
            {
                "id": 8,
                "custom_name": "diarizing voice",
                "model_name": "gpt-realtime",
                "transcription_model_name": "gpt-4o-transcribe-diarize",
            }
        ],
    }

    id_mapper, _ = import_service.import_data(export_data, EntityType.OPENAI_REALTIME_CONFIG)

    [created_id] = id_mapper.get_created_ids(EntityType.OPENAI_REALTIME_CONFIG)
    config = OpenAIRealtimeConfig.objects.get(id=created_id)
    assert config.transcription_model_name == "gpt-4o-transcribe-diarize"
