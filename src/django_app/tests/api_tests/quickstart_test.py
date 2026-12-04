import threading
import time

import pytest
from django.db import connection, transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import status
from ai_models.models import (
    DefaultModels,
    EmbeddingConfig,
    EmbeddingModel,
    LLMConfig,
    LLMModel,
    Provider,
)
from tables.models.realtime_models import OpenAIRealtimeConfig
from ai_models.domain.specs import ModelKind
from ai_models.repository import CatalogRepository
from ai_models.services.config_validation import ConfigValidationService
from tables.services.quickstart_service import QuickstartService
from tables.services.secrets import secret_service
from tests.ai_models_tests.builtin_models import seed_builtin_models
from tests.ai_models_tests.factories import make_runtime_catalog
from tests.rbac_cross_org_fixtures import acme  # noqa: F401

from tests.fixtures import *
from tests.rbac_cross_org_fixtures import beta  # noqa: F401

QUICKSTART_TAG = "quickstart:latest"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def quickstart_url():
    return reverse("quickstart")


@pytest.fixture
def quickstart_apply_url():
    return reverse("quickstart_apply")


@pytest.fixture
def openai_provider_seeded(openai_provider):
    """Quickstart resolves its models among the provider's built-in rows."""
    LLMModel.objects.get_or_create(name="gpt-6-luna", llm_provider=openai_provider)
    EmbeddingModel.objects.get_or_create(
        name="text-embedding-3-small", embedding_provider=openai_provider
    )
    return openai_provider


# ---------------------------------------------------------------------------
# GET /api/quickstart/
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_get_quickstart_no_history(auth_client, quickstart_url):
    response = auth_client.get(quickstart_url)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert "openai" in response.data["supported_providers"]
    assert response.data["last_config"] is None
    assert response.data["is_synced"] is False


@pytest.mark.django_db
def test_get_quickstart_shows_last_config_after_run(
    auth_client, quickstart_url, openai_provider_seeded
):
    auth_client.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-test"}, format="json"
    )

    response = auth_client.get(quickstart_url)

    assert response.status_code == status.HTTP_200_OK, response.content
    last = response.data["last_config"]
    assert last is not None
    assert last["config_name"] == "quickstart_openai"
    assert last["llm_config"] is not None
    assert last["embedding_config"] is not None


@pytest.mark.django_db
def test_get_quickstart_is_synced_false_before_apply(
    auth_client, quickstart_url, openai_provider_seeded
):
    auth_client.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-test"}, format="json"
    )

    response = auth_client.get(quickstart_url)

    assert response.data["is_synced"] is False


@pytest.mark.django_db
def test_get_quickstart_is_synced_true_after_apply(
    auth_client, quickstart_url, quickstart_apply_url, openai_provider_seeded
):
    auth_client.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-test"}, format="json"
    )
    auth_client.post(quickstart_apply_url, format="json")

    response = auth_client.get(quickstart_url)

    assert response.data["is_synced"] is True


@pytest.mark.django_db
def test_get_quickstart_renders_llm_config_created_at_and_stays_synced(
    auth_client, quickstart_url, quickstart_apply_url, openai_provider_seeded
):
    before = timezone.now()
    created = auth_client.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-test"}, format="json"
    )
    applied = auth_client.post(quickstart_apply_url, format="json")
    assert created.status_code == status.HTTP_200_OK, created.content
    assert applied.status_code == status.HTTP_200_OK, applied.content

    response = auth_client.get(quickstart_url)

    assert response.status_code == status.HTTP_200_OK, response.content
    body = response.json()
    assert body["is_synced"] is True
    rendered = body["last_config"]["llm_config"]["created_at"]
    created_at = parse_datetime(rendered)
    assert created_at is not None, f"created_at is not an ISO datetime: {rendered!r}"
    assert created_at >= before


# ---------------------------------------------------------------------------
# POST /api/quickstart/
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_post_quickstart_success(auth_client, quickstart_url, openai_provider_seeded):
    response = auth_client.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-test"}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["config_name"] == "quickstart_openai"
    assert response.data["configs"]["llm_config"] is not None
    assert response.data["configs"]["embedding_config"] is not None


@pytest.mark.django_db
def test_post_quickstart_creates_configs_in_db(
    auth_client, quickstart_url, openai_provider_seeded
):
    auth_client.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-test"}, format="json"
    )

    assert LLMConfig.objects.filter(custom_name="quickstart_openai").exists()
    assert EmbeddingConfig.objects.filter(custom_name="quickstart_openai").exists()
    # One OpenAI realtime config carries both the realtime and transcription keys.
    realtime = OpenAIRealtimeConfig.objects.get(custom_name="quickstart_openai")
    assert realtime.api_key_secret_id is not None
    assert realtime.transcription_api_key_secret_id is not None


def _assert_stored_as_catalog_defaults(config, kind, provider_name, **overrides):
    service = ConfigValidationService()
    assert config.parameters == {**service.defaults(kind, provider_name, config.model.name), **overrides}
    service.validate(kind, provider_name, config.model.name, config.parameters, config.connection, config.org_id)


@pytest.mark.django_db
def test_post_quickstart_openai_llm_config_uses_low_reasoning_and_large_token_budget(
    auth_client, quickstart_url, openai_provider_seeded
):
    response = auth_client.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-test"}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    llm_config = LLMConfig.objects.get(custom_name="quickstart_openai")
    _assert_stored_as_catalog_defaults(
        llm_config, ModelKind.LLM, "openai", reasoning_effort="low", max_tokens=100000
    )
    embedding_config = EmbeddingConfig.objects.get(custom_name="quickstart_openai")
    _assert_stored_as_catalog_defaults(embedding_config, ModelKind.EMBEDDING, "openai")
    assert (llm_config.connection, embedding_config.connection) == ({}, {})


@pytest.mark.django_db
@pytest.mark.parametrize(
    "provider_name, embedding_overrides",
    [
        # GraphRAG's vector store holds 1536 dimensions; the model returns 3072 by default.
        ("gemini", {"dimensions": 1536}),
        ("cohere", {}),
        ("mistral", {}),
    ],
)
def test_post_quickstart_non_openai_llm_config_keeps_model_defaults(
    auth_client, quickstart_url, provider_name, embedding_overrides
):
    seed_builtin_models()

    response = auth_client.post(
        quickstart_url, {"provider": provider_name, "api_key": "sk-test"}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    llm_config = LLMConfig.objects.get(custom_name=f"quickstart_{provider_name}")
    _assert_stored_as_catalog_defaults(llm_config, ModelKind.LLM, provider_name)
    embedding_config = EmbeddingConfig.objects.get(custom_name=f"quickstart_{provider_name}")
    _assert_stored_as_catalog_defaults(
        embedding_config, ModelKind.EMBEDDING, provider_name, **embedding_overrides
    )


@pytest.mark.django_db
@pytest.mark.parametrize("provider_name", list(QuickstartService.PROVIDER_CONFIGS))
def test_quickstart_uses_the_built_in_catalog_models_and_stores_valid_configs(
    acme, provider_name  # noqa: F811
):
    seed_builtin_models()

    # A service-level caller has no user.
    result = QuickstartService().quickstart(
        provider=provider_name, org_id=acme.id, user=None, api_key="sk-test"
    )

    assert result["success"], result
    assert not LLMModel.objects.filter(is_custom=True).exists()
    assert not EmbeddingModel.objects.filter(is_custom=True).exists()
    service = ConfigValidationService()
    for kind, config in (
        (ModelKind.LLM, result["llm_config"]),
        (ModelKind.EMBEDDING, result["embedding_config"]),
    ):
        assert config.model.org_id is None
        service.validate(
            kind, provider_name, config.model.name, config.parameters, config.connection, acme.id
        )


@pytest.mark.django_db
def test_quickstart_finds_built_in_models_under_a_provider_alias(acme):  # noqa: F811
    # An older database stores the Gemini provider row as google_ai.
    provider = Provider.objects.create(name="google_ai")
    llm = LLMModel.objects.create(name="gemini-3.8-flash", llm_provider=provider)
    embedding = EmbeddingModel.objects.create(
        name="gemini-embedding-001", embedding_provider=provider
    )

    result = QuickstartService().quickstart(
        provider="gemini", org_id=acme.id, user=None, api_key="sk-test"
    )

    assert result["success"], result
    assert (result["llm_config"].model, result["embedding_config"].model) == (llm, embedding)
    # The catalog allows task_type on gemini-embedding-001, so its default is stored.
    assert result["embedding_config"].parameters == {
        "task_type": "retrieval_document",
        "dimensions": 1536,
    }


@pytest.mark.django_db
def test_post_quickstart_leaves_out_a_choice_the_catalog_does_not_allow_for_the_model(
    auth_client, quickstart_url, openai_provider_seeded, monkeypatch
):
    # This catalog does not know gpt-6-luna, so it gets OpenAI's common settings, which
    # hold max_tokens but not reasoning_effort.
    repository = CatalogRepository(make_runtime_catalog())
    monkeypatch.setattr(CatalogRepository, "default", classmethod(lambda cls: repository))

    response = auth_client.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-test"}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    llm_config = LLMConfig.objects.get(custom_name="quickstart_openai")
    assert llm_config.parameters == {"temperature": 0.7, "max_tokens": 100000}


@pytest.mark.django_db
def test_post_quickstart_applies_quickstart_tag(
    auth_client, quickstart_url, openai_provider_seeded
):
    auth_client.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-test"}, format="json"
    )

    assert LLMConfig.objects.filter(
        tags__name=QUICKSTART_TAG, tags__predefined=True
    ).exists()
    assert EmbeddingConfig.objects.filter(
        tags__name=QUICKSTART_TAG, tags__predefined=True
    ).exists()


@pytest.mark.django_db
def test_post_quickstart_tag_moves_to_new_config_on_second_run(
    auth_client, quickstart_url, openai_provider_seeded
):
    auth_client.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-test"}, format="json"
    )
    auth_client.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-test-2"}, format="json"
    )

    # Exactly one LLMConfig should carry the quickstart:latest tag
    tagged = LLMConfig.objects.filter(tags__name=QUICKSTART_TAG, tags__predefined=True)
    assert tagged.count() == 1
    assert tagged.first().custom_name == "quickstart_openai_1"

    # Old config must no longer carry the tag
    old = LLMConfig.objects.get(custom_name="quickstart_openai")
    assert not old.tags.filter(name=QUICKSTART_TAG, predefined=True).exists()


@pytest.mark.django_db
def test_post_quickstart_unique_name_on_second_run(
    auth_client, quickstart_url, openai_provider_seeded
):
    auth_client.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-test"}, format="json"
    )
    response = auth_client.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-test-2"}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["config_name"] == "quickstart_openai_1"


@pytest.mark.django_db
def test_post_quickstart_name_ignores_configs_of_another_org(
    auth_client, quickstart_url, openai_provider_seeded, beta
):
    LLMConfig.objects.create(custom_name="quickstart_openai_5", org=beta)

    response = auth_client.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-test"}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["config_name"] == "quickstart_openai"


@pytest.mark.django_db
def test_post_quickstart_skips_name_whose_secret_outlived_its_configs(
    auth_client, quickstart_url, openai_provider_seeded, default_org
):
    secret_service.create(
        text="sk-old", org_id=default_org.id, name="quickstart-openai-api-key"
    )

    response = auth_client.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-test"}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["config_name"] == "quickstart_openai_1"


@pytest.mark.django_db
def test_post_quickstart_ignores_overlong_numeric_suffix(
    auth_client, quickstart_url, openai_provider_seeded, default_org
):
    LLMConfig.objects.create(custom_name="quickstart_openai_" + "9" * 120, org=default_org)

    response = auth_client.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-test"}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["config_name"] == "quickstart_openai_1"


@pytest.mark.django_db
def test_post_quickstart_skips_a_generated_name_with_a_long_suffix(
    auth_client, quickstart_url, openai_provider_seeded, default_org
):
    LLMConfig.objects.create(custom_name="quickstart_openai_999999999", org=default_org)
    payload = {"provider": "openai", "api_key": "sk-test"}

    first = auth_client.post(quickstart_url, payload, format="json")
    second = auth_client.post(quickstart_url, payload, format="json")

    assert first.status_code == status.HTTP_200_OK, first.content
    assert second.status_code == status.HTTP_200_OK, second.content
    assert first.data["config_name"] == "quickstart_openai_1000000000"
    assert second.data["config_name"] == "quickstart_openai_1000000001"


@pytest.mark.django_db
def test_post_quickstart_invalid_provider(auth_client, quickstart_url):
    response = auth_client.post(
        quickstart_url, {"provider": "nonexistent", "api_key": "sk-test"}, format="json"
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content


@pytest.mark.django_db
def test_post_quickstart_does_not_auto_apply_to_default_models(
    auth_client, quickstart_url, openai_provider_seeded, default_org
):
    auth_client.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-test"}, format="json"
    )

    dm = DefaultModels.load_for_org(default_org.id)
    assert dm.agent_llm_config is None
    assert dm.embedding_config is None


# ---------------------------------------------------------------------------
# POST /api/quickstart/apply/
# ---------------------------------------------------------------------------

QUICKSTART_LLM_FIELDS = (
    "agent_llm_config",
    "flow_assistant_llm_config",
    "cdt_llm_config",
)


@pytest.fixture
def quickstart_configs(auth_client, quickstart_url, openai_provider_seeded):
    """Run quickstart once and return its LLM and embedding configs."""
    response = auth_client.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-test"}, format="json"
    )
    assert response.status_code == status.HTTP_200_OK, response.content
    return (
        LLMConfig.objects.get(custom_name="quickstart_openai"),
        EmbeddingConfig.objects.get(custom_name="quickstart_openai"),
    )


@pytest.fixture
def chosen_defaults(default_org, openai_realtime_model_config, realtime_transcription_config):
    """A DefaultModels row whose every default the user already chose."""
    own_llm = LLMConfig.objects.create(custom_name="own llm", org=default_org)
    own_embedding = EmbeddingConfig.objects.create(custom_name="own embedding", org=default_org)
    DefaultModels.objects.create(
        org=default_org,
        **{field_name: own_llm for field_name in QUICKSTART_LLM_FIELDS},
        embedding_config=own_embedding,
        voice_llm_config=openai_realtime_model_config,
        transcription_llm_config=realtime_transcription_config,
    )
    return own_llm, own_embedding


def _default_ids(org) -> dict[str, int | None]:
    dm = DefaultModels.objects.get(org=org)
    return {
        field_name: getattr(dm, f"{field_name}_id")
        for field_name in (
            *QUICKSTART_LLM_FIELDS,
            "embedding_config",
            "voice_llm_config",
            "transcription_llm_config",
        )
    }


@pytest.mark.parametrize("body", [{"overwrite": False}, {"overwrite": True}])
@pytest.mark.django_db
def test_post_apply_fills_every_quickstart_default_of_an_empty_row(
    auth_client, quickstart_apply_url, quickstart_configs, default_org, body
):
    llm, embedding = quickstart_configs

    response = auth_client.post(quickstart_apply_url, body, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _default_ids(default_org) == {
        "agent_llm_config": llm.id,
        "flow_assistant_llm_config": llm.id,
        "cdt_llm_config": llm.id,
        "embedding_config": embedding.id,
        "voice_llm_config": None,
        "transcription_llm_config": None,
    }


@pytest.mark.parametrize("body", [None, {}, {"overwrite": False}])
@pytest.mark.django_db
def test_post_apply_without_overwrite_fills_only_empty_defaults(
    auth_client, quickstart_apply_url, quickstart_configs, default_org, body
):
    llm, embedding = quickstart_configs
    own_llm = LLMConfig.objects.create(custom_name="own llm", org=default_org)
    DefaultModels.objects.create(
        org=default_org, agent_llm_config=own_llm, flow_assistant_llm_config=own_llm
    )

    response = auth_client.post(quickstart_apply_url, body, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _default_ids(default_org) == {
        "agent_llm_config": own_llm.id,
        "flow_assistant_llm_config": own_llm.id,
        "cdt_llm_config": llm.id,
        "embedding_config": embedding.id,
        "voice_llm_config": None,
        "transcription_llm_config": None,
    }


@pytest.mark.django_db
def test_post_apply_with_overwrite_replaces_quickstart_defaults_but_not_voice(
    auth_client,
    quickstart_apply_url,
    quickstart_configs,
    chosen_defaults,
    default_org,
    openai_realtime_model_config,
    realtime_transcription_config,
):
    llm, embedding = quickstart_configs

    response = auth_client.post(quickstart_apply_url, {"overwrite": True}, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _default_ids(default_org) == {
        "agent_llm_config": llm.id,
        "flow_assistant_llm_config": llm.id,
        "cdt_llm_config": llm.id,
        "embedding_config": embedding.id,
        "voice_llm_config": openai_realtime_model_config.id,
        "transcription_llm_config": realtime_transcription_config.id,
    }


def _wait_until_blocked_or_done(worker: threading.Thread, timeout: float = 10) -> None:
    """Return once `worker` finished or a connection waits on a row lock."""
    deadline = time.monotonic() + timeout
    while worker.is_alive() and time.monotonic() < deadline:
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM pg_locks WHERE NOT granted")
            if cursor.fetchone()[0]:
                return
        time.sleep(0.01)
    if worker.is_alive():
        pytest.fail("the apply neither finished nor waited on a lock")


@pytest.mark.django_db(transaction=True)
def test_post_apply_keeps_a_default_another_request_saved_meanwhile(
    auth_client,
    quickstart_apply_url,
    quickstart_configs,
    default_org,
):
    """An apply that starts while another request is saving the agent default decides
    which defaults are empty only once that save committed: it keeps the saved default
    instead of overwriting it with the quickstart config, and still fills the others."""
    llm, embedding = quickstart_configs
    own_llm = LLMConfig.objects.create(custom_name="own llm", org=default_org)
    DefaultModels.objects.create(org=default_org)
    responses = []

    def apply():
        try:
            responses.append(
                auth_client.post(quickstart_apply_url, {"overwrite": False}, format="json")
            )
        finally:
            connection.close()

    applier = threading.Thread(target=apply)
    # The other request has written the agent default and not committed yet.
    with transaction.atomic():
        DefaultModels.objects.filter(org=default_org).update(agent_llm_config=own_llm)
        applier.start()
        _wait_until_blocked_or_done(applier)
    applier.join(timeout=10)

    assert not applier.is_alive()
    [response] = responses
    assert response.status_code == status.HTTP_200_OK, response.content
    assert _default_ids(default_org) == {
        "agent_llm_config": own_llm.id,
        "flow_assistant_llm_config": llm.id,
        "cdt_llm_config": llm.id,
        "embedding_config": embedding.id,
        "voice_llm_config": None,
        "transcription_llm_config": None,
    }


@pytest.mark.parametrize("overwrite", ["maybe"])
@pytest.mark.django_db
def test_post_apply_rejects_an_overwrite_that_is_not_a_boolean(
    auth_client, quickstart_apply_url, quickstart_configs, default_org, overwrite
):
    response = auth_client.post(quickstart_apply_url, {"overwrite": overwrite}, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert response.data["message"].startswith("overwrite:")
    assert not DefaultModels.objects.filter(org=default_org).exists()


@pytest.mark.django_db
def test_post_apply_returns_404_when_no_quickstart(auth_client, quickstart_apply_url):
    response = auth_client.post(quickstart_apply_url, format="json")

    assert response.status_code == status.HTTP_404_NOT_FOUND, response.content


@pytest.mark.django_db
def test_post_apply_response_lists_one_default_per_role(
    auth_client, quickstart_apply_url, quickstart_configs
):
    llm, embedding = quickstart_configs

    response = auth_client.post(quickstart_apply_url, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert {field_name: response.data[field_name] for field_name in QUICKSTART_LLM_FIELDS} == {
        field_name: llm.id for field_name in QUICKSTART_LLM_FIELDS
    }
    assert response.data["embedding_config"] == embedding.id
    assert response.data["voice_llm_config"] is None
    assert response.data["transcription_llm_config"] is None
    assert not {
        "agent_fcm_llm_config",
        "project_manager_llm_config",
        "memory_llm_config",
        "memory_embedding_config",
    } & set(response.data)


@pytest.mark.parametrize("field_name", [*QUICKSTART_LLM_FIELDS, "embedding_config"])
@pytest.mark.django_db
def test_get_quickstart_is_not_synced_once_any_quickstart_default_differs(
    auth_client, quickstart_url, quickstart_apply_url, quickstart_configs, default_org, field_name
):
    auth_client.post(quickstart_apply_url, {"overwrite": True}, format="json")
    config_model = EmbeddingConfig if field_name == "embedding_config" else LLMConfig
    other_config = config_model.objects.create(custom_name="other", org=default_org)
    DefaultModels.objects.filter(org=default_org).update(**{field_name: other_config})

    response = auth_client.get(quickstart_url)

    assert response.data["is_synced"] is False


@pytest.mark.django_db
def test_get_quickstart_ignores_voice_and_transcription_for_is_synced(
    auth_client,
    quickstart_url,
    quickstart_apply_url,
    quickstart_configs,
    default_org,
    openai_realtime_model_config,
    realtime_transcription_config,
):
    auth_client.post(quickstart_apply_url, {"overwrite": True}, format="json")
    DefaultModels.objects.filter(org=default_org).update(
        voice_llm_config=openai_realtime_model_config,
        transcription_llm_config=realtime_transcription_config,
    )

    response = auth_client.get(quickstart_url)

    assert response.data["is_synced"] is True


@pytest.mark.django_db
def test_post_apply_uses_latest_tagged_config(
    auth_client, quickstart_url, quickstart_apply_url, openai_provider_seeded, default_org
):
    """Apply always uses the config carrying the quickstart:latest tag."""
    auth_client.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-test"}, format="json"
    )
    auth_client.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-test-2"}, format="json"
    )

    auth_client.post(quickstart_apply_url, format="json")

    dm = DefaultModels.objects.get(org=default_org)
    latest_llm = LLMConfig.objects.filter(
        tags__name=QUICKSTART_TAG, tags__predefined=True
    ).first()
    assert dm.agent_llm_config_id == latest_llm.id
