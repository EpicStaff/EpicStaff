"""With REALTIME_ENABLED off, every import path leaves out the voice configs of a file and
imports the rest; an import job lists what it left out in its result's `skipped`."""

import os

import pytest
from ai_models.models import LLMConfig, LLMModel, Provider
from django.test import override_settings
from django.urls import reverse
from rest_framework import status
from realtime.models import GeminiRealtimeConfig, OpenAIRealtimeConfig
from tables.import_export.enums import EntityType
from tables.import_export.export_format_strategies import ArchiveExportFormatStrategy
from tables.import_export.registry import entity_registry
from tables.import_export.services.export_service import ExportService
from tables.import_export.services.partial_export_service import (
    GraphPartialExportService,
    NodeRef,
)
from tables.models import Graph, TransferJob
from tables.models.graph_models import ClassificationDecisionTableNode
from tables.services.transfer_jobs.archive_store import TransferArchiveStore
from tables.services.transfer_jobs.runner import IMPORT_ARCHIVE_NAME, TransferJobRunner
from tests.helpers import UNRESTRICTED_EXPORT_POLICY, data_to_json_file
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.storage_backend_fake import FakeStorageBackend

LLM_CONFIG_NAME = "voice-file-llm-config"
# In file order: the OpenAI config comes first.
VOICE_CONFIG_ENTRIES = {
    EntityType.OPENAI_REALTIME_CONFIG: [
        {"id": 901, "custom_name": "Front desk voice", "model_name": "gpt-realtime-1.5"}
    ],
    EntityType.GEMINI_REALTIME_CONFIG: [
        {"id": 902, "custom_name": "Night line voice", "model_name": "gemini-3.1-flash-live-preview"}
    ],
}
SKIPPED_VOICE_CONFIGS = [
    {"entity_type": "OpenAIRealtimeConfig", "entity_id": 901, "name": "Front desk voice", "reason": "disabled"},
    {"entity_type": "GeminiRealtimeConfig", "entity_id": 902, "name": "Night line voice", "reason": "disabled"},
]


@pytest.fixture
def acme_client(client_as, admin_acme, acme):
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return client


@pytest.fixture
def classifier(beta):
    """A node in another org whose LLM config the import creates in Acme."""
    llm_config = LLMConfig.objects.create(
        custom_name=LLM_CONFIG_NAME,
        model=LLMModel.objects.create(
            name="voice-file-model",
            llm_provider=Provider.objects.get_or_create(name="openai")[0],
        ),
        org=beta,
    )
    return ClassificationDecisionTableNode.objects.create(
        graph=Graph.objects.create(name="Voice file flow", org=beta),
        node_name="Classifier",
        default_llm_config=llm_config,
    )


def _flow_export(classifier, voice_entries=VOICE_CONFIG_ENTRIES):
    result = ExportService(entity_registry).export_entities(
        EntityType.GRAPH, [classifier.graph_id], policy=UNRESTRICTED_EXPORT_POLICY
    )
    result.data.update(voice_entries)
    return result


def _import_by_job(client, admin, org, classifier, voice_entries=VOICE_CONFIG_ENTRIES) -> TransferJob:
    store = TransferArchiveStore(backend=FakeStorageBackend())
    job = TransferJob.objects.create(
        org=org,
        created_by=admin,
        kind=TransferJob.Kind.IMPORT,
        main_entity=TransferJob.MainEntity.FLOW,
        request={"settings": {}},
    )
    path = ArchiveExportFormatStrategy().render_to_file(_flow_export(classifier, voice_entries))
    try:
        with open(path, "rb") as archive:
            job.archive_key = store.upload_file(job.id, IMPORT_ARCHIVE_NAME, archive)
    finally:
        os.unlink(path)
    job.save(update_fields=["archive_key"])

    TransferJobRunner(store=store).run(job.id)

    job.refresh_from_db()
    assert job.status == TransferJob.Status.COMPLETED, job.error
    return job


def _import_synchronously(client, admin, org, classifier):
    file = data_to_json_file(data=_flow_export(classifier).data, filename="flow.json")
    response = client.post(reverse("graphs-import-entity"), {"file": file}, format="multipart")
    assert response.status_code == status.HTTP_200_OK, response.content


def _import_partially(client, admin, org, classifier):
    export_data = (
        GraphPartialExportService(entity_registry)
        .export(
            [NodeRef(entity_type=EntityType.CLASSIFICATION_DECISION_TABLE_NODE, node_id=classifier.id)],
            org_id=classifier.graph.org_id,
            policy=UNRESTRICTED_EXPORT_POLICY,
        )
        .data
    )
    export_data.update(VOICE_CONFIG_ENTRIES)
    target = Graph.objects.create(name="Target", org=org)
    response = client.post(
        reverse("graphs-partial-import", args=[target.id]),
        {"file": data_to_json_file(data=export_data, filename="nodes.json")},
        format="multipart",
    )
    assert response.status_code == status.HTTP_200_OK, response.content


@pytest.mark.django_db
@pytest.mark.parametrize(
    "import_file",
    [_import_by_job, _import_synchronously, _import_partially],
    ids=["transfer-job", "synchronous", "partial"],
)
def test_with_realtime_off_an_import_creates_everything_but_the_voice_configs(
    acme_client, admin_acme, acme, classifier, import_file
):
    with override_settings(REALTIME_ENABLED=False):
        import_file(acme_client, admin_acme, acme, classifier)

    assert LLMConfig.objects.filter(org=acme, custom_name=LLM_CONFIG_NAME).exists()
    assert not OpenAIRealtimeConfig.objects.filter(org=acme).exists()
    assert not GeminiRealtimeConfig.objects.filter(org=acme).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "realtime_enabled, skipped, created_voice_configs",
    [
        (False, SKIPPED_VOICE_CONFIGS, []),
        (True, [], ["Front desk voice", "Night line voice"]),
    ],
    ids=["off", "on"],
)
def test_an_import_job_reports_the_voice_configs_it_left_out(
    acme_client, admin_acme, acme, classifier, realtime_enabled, skipped, created_voice_configs
):
    with override_settings(REALTIME_ENABLED=realtime_enabled):
        job = _import_by_job(acme_client, admin_acme, acme, classifier)

    assert job.result["skipped"] == skipped
    assert [
        *OpenAIRealtimeConfig.objects.filter(org=acme).values_list("custom_name", flat=True),
        *GeminiRealtimeConfig.objects.filter(org=acme).values_list("custom_name", flat=True),
    ] == created_voice_configs


@pytest.mark.django_db
def test_a_skipped_entry_is_named_by_its_custom_name_else_its_name_else_not_at_all(
    acme_client, admin_acme, acme, classifier
):
    voice_entries = {
        EntityType.OPENAI_REALTIME_CONFIG: [
            {"id": 901, "custom_name": "Front desk voice", "name": "ignored", "model_name": "gpt-realtime-1.5"},
            {"id": 903, "name": "Back office voice", "model_name": "gpt-realtime-1.5"},
            {"id": 904, "model_name": "gpt-realtime-1.5"},
        ],
    }

    with override_settings(REALTIME_ENABLED=False):
        job = _import_by_job(acme_client, admin_acme, acme, classifier, voice_entries)

    assert job.result["skipped"] == [
        {"entity_type": "OpenAIRealtimeConfig", "entity_id": 901, "name": "Front desk voice", "reason": "disabled"},
        {"entity_type": "OpenAIRealtimeConfig", "entity_id": 903, "name": "Back office voice", "reason": "disabled"},
        {"entity_type": "OpenAIRealtimeConfig", "entity_id": 904, "name": None, "reason": "disabled"},
    ]
