"""Export files written before the deprecated realtime models were deleted still carry
`RealtimeAgent`, `RealtimeModel`, `RealtimeConfig`, `RealtimeTranscriptionModel` and
`RealtimeTranscriptionConfig` entries. The importer drops them silently: the import
succeeds and its result is as if they were never in the file.

Files of every version reach the importer through the same entry point, so both a
current file and an older one, which is converted version by version first, are imported
through it here.
"""

import io
import json

import pytest

from tables.import_export.enums import EntityType
from tables.import_export.schemas import ImportSettings
from realtime.models import OpenAIRealtimeConfig
from tables.services.import_export_service import ViewSetImportExportService
from tests.rbac_cross_org_fixtures import beta, superadmin  # noqa: F401

# Keyed by the strings old files use: the entity types themselves are removed.
DELETED_REALTIME_ENTRIES = {
    "RealtimeModel": [
        {"id": 10, "name": "gpt-realtime-1.5", "provider_name": "openai", "is_custom": False}
    ],
    "RealtimeConfig": [
        {"id": 11, "custom_name": "legacy voice", "realtime_model": 10, "tags": []}
    ],
    "RealtimeTranscriptionModel": [
        {"id": 12, "name": "whisper-1", "provider_name": "openai", "is_custom": False}
    ],
    "RealtimeTranscriptionConfig": [
        {
            "id": 13,
            "custom_name": "legacy transcription",
            "realtime_transcription_model": 12,
            "tags": [],
        }
    ],
    "RealtimeAgent": [
        {"id": 14, "agent": 14, "wake_word": "hey", "stop_prompt": "stop", "voice": "alloy"}
    ],
}


@pytest.mark.django_db
@pytest.mark.parametrize("version", [7, 2], ids=["current-version", "version-2"])
def test_file_with_deleted_realtime_types_imports_as_if_they_were_absent(
    version, beta, superadmin, openai_provider
):
    # `openai_provider` is the provider the old model entries name, as on the server
    # that wrote the file.
    export_file = {
        "main_entity": EntityType.OPENAI_REALTIME_CONFIG,
        "version": version,
        **DELETED_REALTIME_ENTRIES,
        EntityType.OPENAI_REALTIME_CONFIG: [
            {"id": 20, "custom_name": "live voice", "model_name": "gpt-realtime-1.5"}
        ],
    }

    summary = ViewSetImportExportService(EntityType.OPENAI_REALTIME_CONFIG).import_entity(
        io.BytesIO(json.dumps(export_file).encode()),
        superadmin,
        settings=ImportSettings(),
        org_id=beta.id,
    )

    # Besides the entity types, every import result lists the file's skipped entries, its
    # warnings and the secret names it left unbound; this file has no code, so no name is left unbound
    # and no Secret entry appears.
    assert set(summary) == {"OpenAIRealtimeConfig", "skipped", "warnings", "missing_secrets"}
    assert summary["missing_secrets"] == []
    assert summary["warnings"] == []
    assert summary["OpenAIRealtimeConfig"]["created"]["count"] == 1
    assert list(
        OpenAIRealtimeConfig.objects.filter(org=beta).values_list("custom_name", "model_name")
    ) == [("live voice", "gpt-realtime-1.5")]
