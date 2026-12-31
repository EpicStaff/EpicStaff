import threading
import time

import pytest
from django.db import connection, transaction
from django.test import override_settings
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
from realtime.models import GeminiRealtimeConfig, OpenAIRealtimeConfig
from ai_models.domain.specs import ModelKind
from ai_models.repository import CatalogRepository
from ai_models.services.config_validation import ConfigValidationService
from tables.services.quickstart_service import QuickstartService
from tables.services.secrets import secret_service
from tests.ai_models_tests.builtin_models import seed_builtin_models
from tests.ai_models_tests.factories import make_runtime_catalog
from tests.rbac_cross_org_fixtures import acme  # noqa: F401

from tests.error_envelope import error_codes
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
def test_get_quickstart_reports_the_last_config_and_whether_it_is_applied(
    auth_client, quickstart_url, quickstart_apply_url, openai_provider_seeded
):
    before_any_run = auth_client.get(quickstart_url)
    assert before_any_run.status_code == status.HTTP_200_OK, before_any_run.content
    assert "openai" in before_any_run.data["supported_providers"]
    assert before_any_run.data["last_config"] is None
    assert before_any_run.data["is_synced"] is False

    started = timezone.now()
    auth_client.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-test"}, format="json"
    )
    before_apply = auth_client.get(quickstart_url)
    last = before_apply.data["last_config"]
    assert last["config_name"] == "quickstart_openai"
    assert last["llm_config"] is not None
    assert last["embedding_config"] is not None
    assert before_apply.data["is_synced"] is False

    applied = auth_client.post(quickstart_apply_url, format="json")
    assert applied.status_code == status.HTTP_200_OK, applied.content
    after_apply = auth_client.get(quickstart_url).json()
    assert after_apply["is_synced"] is True
    created_at = parse_datetime(after_apply["last_config"]["llm_config"]["created_at"])
    assert created_at is not None
    assert created_at >= started


# ---------------------------------------------------------------------------
# POST /api/quickstart/
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_post_quickstart_creates_the_bundle_without_applying_it(
    auth_client, quickstart_url, openai_provider_seeded, default_org
):
    response = auth_client.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-test"}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["config_name"] == "quickstart_openai"
    llm_config = LLMConfig.objects.get(custom_name="quickstart_openai")
    embedding_config = EmbeddingConfig.objects.get(custom_name="quickstart_openai")
    assert response.data["configs"]["llm_config"] is not None
    assert response.data["configs"]["embedding_config"] is not None
    assert llm_config.tags.filter(name=QUICKSTART_TAG, predefined=True).exists()
    assert embedding_config.tags.filter(name=QUICKSTART_TAG, predefined=True).exists()
    # One OpenAI realtime config carries both the realtime and transcription keys.
    realtime = OpenAIRealtimeConfig.objects.get(custom_name="quickstart_openai")
    assert realtime.api_key_secret_id is not None
    assert realtime.transcription_api_key_secret_id is not None
    default_models = DefaultModels.load_for_org(default_org.id)
    assert default_models.agent_llm_config is None
    assert default_models.embedding_config is None


def _assert_stored_as_catalog_defaults(config, kind, provider_name, **overrides):
    service = ConfigValidationService()
    assert config.parameters == {**service.defaults(kind, provider_name, config.model.name), **overrides}
    service.validate(kind, provider_name, config.model.name, config.parameters, config.connection, config.org_id)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "provider_name, llm_overrides, embedding_overrides",
    [
        # A reasoning model: low effort and a large budget leave room for the answer.
        ("openai", {"reasoning_effort": "low", "max_tokens": 100000}, {}),
        # GraphRAG's vector store holds 1536 dimensions; the model returns 3072 by default.
        ("gemini", {}, {"dimensions": 1536}),
        ("cohere", {}, {}),
        ("mistral", {}, {}),
    ],
)
def test_post_quickstart_stores_valid_configs_on_the_built_in_catalog_models(
    auth_client, quickstart_url, provider_name, llm_overrides, embedding_overrides
):
    seed_builtin_models()

    response = auth_client.post(
        quickstart_url, {"provider": provider_name, "api_key": "sk-test"}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert not LLMModel.objects.filter(is_custom=True).exists()
    assert not EmbeddingModel.objects.filter(is_custom=True).exists()
    llm_config = LLMConfig.objects.get(custom_name=f"quickstart_{provider_name}")
    embedding_config = EmbeddingConfig.objects.get(custom_name=f"quickstart_{provider_name}")
    assert (llm_config.model.org_id, embedding_config.model.org_id) == (None, None)
    assert (llm_config.connection, embedding_config.connection) == ({}, {})
    _assert_stored_as_catalog_defaults(llm_config, ModelKind.LLM, provider_name, **llm_overrides)
    _assert_stored_as_catalog_defaults(
        embedding_config, ModelKind.EMBEDDING, provider_name, **embedding_overrides
    )


@pytest.mark.django_db
@pytest.mark.parametrize("provider_name", ["openai", "gemini"])
def test_post_quickstart_with_realtime_off_creates_no_voice_config(
    auth_client, quickstart_url, provider_name
):
    seed_builtin_models()

    with override_settings(REALTIME_ENABLED=False):
        response = auth_client.post(
            quickstart_url, {"provider": provider_name, "api_key": "sk-test"}, format="json"
        )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert LLMConfig.objects.filter(custom_name=f"quickstart_{provider_name}").exists()
    assert not OpenAIRealtimeConfig.objects.exists()
    assert not GeminiRealtimeConfig.objects.exists()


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
def test_post_quickstart_tag_moves_to_new_config_on_second_run(
    auth_client, quickstart_url, openai_provider_seeded
):
    auth_client.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-test"}, format="json"
    )
    second = auth_client.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-test-2"}, format="json"
    )

    assert second.data["config_name"] == "quickstart_openai_1"
    tagged = LLMConfig.objects.filter(tags__name=QUICKSTART_TAG, tags__predefined=True)
    assert list(tagged.values_list("custom_name", flat=True)) == ["quickstart_openai_1"]


@pytest.mark.django_db
def test_a_config_restored_after_a_newer_quickstart_comes_back_without_the_tag(
    auth_client, quickstart_url, openai_provider_seeded
):
    body = {"provider": "openai", "api_key": "sk-test"}
    assert auth_client.post(quickstart_url, body, format="json").status_code == 200
    first = {
        "llm-configs": LLMConfig.objects.get(),
        "embedding-configs": EmbeddingConfig.objects.get(),
    }
    for route, config in first.items():
        assert auth_client.delete(f"/api/{route}/{config.pk}/").status_code == 204

    second = auth_client.post(quickstart_url, body, format="json")
    assert second.status_code == 200, second.content
    for route, config in first.items():
        restored = auth_client.post(f"/api/{route}/{config.pk}/restore/")
        assert restored.status_code == 200, restored.content

    for route, config in first.items():
        model = type(config)
        tagged = model.objects.filter(tags__name=QUICKSTART_TAG).values_list("pk", flat=True)
        [newer] = model.objects.exclude(pk=config.pk)
        assert list(tagged) == [newer.pk], route


@pytest.mark.django_db
@pytest.mark.parametrize(
    "taken_by, owner_fixture, taken_name, expected_name",
    [
        # Numbering is per org: another org's configs never shift this org's numbers.
        ("config", "beta", "quickstart_openai_5", "quickstart_openai"),
        # Deleting a bundle's configs keeps its secret, whose name cannot be reused.
        ("secret", "default_org", "quickstart-openai-api-key", "quickstart_openai_1"),
        # A suffix too long for the bundle secret's name is not counted.
        ("config", "default_org", "quickstart_openai_" + "9" * 120, "quickstart_openai_1"),
    ],
    ids=["other-org-config", "leftover-secret", "overlong-suffix"],
)
def test_post_quickstart_picks_a_free_name(
    request,
    auth_client,
    quickstart_url,
    openai_provider_seeded,
    taken_by,
    owner_fixture,
    taken_name,
    expected_name,
):
    owner = request.getfixturevalue(owner_fixture)
    if taken_by == "secret":
        secret_service.create(text="sk-old", org_id=owner.id, name=taken_name)
    else:
        LLMConfig.objects.create(custom_name=taken_name, org=owner)

    response = auth_client.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-test"}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["config_name"] == expected_name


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
def chosen_defaults(default_org):
    """A DefaultModels row whose every default the user already chose."""
    own_llm = LLMConfig.objects.create(custom_name="own llm", org=default_org)
    own_embedding = EmbeddingConfig.objects.create(custom_name="own embedding", org=default_org)
    DefaultModels.objects.create(
        org=default_org,
        **{field_name: own_llm for field_name in QUICKSTART_LLM_FIELDS},
        embedding_config=own_embedding,
    )
    return own_llm, own_embedding


def _default_ids(org) -> dict[str, int | None]:
    dm = DefaultModels.objects.get(org=org)
    return {
        field_name: getattr(dm, f"{field_name}_id")
        for field_name in (
            *QUICKSTART_LLM_FIELDS,
            "embedding_config",
        )
    }


@pytest.mark.parametrize("body", [{"overwrite": False}, {"overwrite": True}])
@pytest.mark.django_db
def test_post_apply_fills_every_quickstart_default_with_the_latest_quickstart(
    auth_client, quickstart_url, quickstart_apply_url, openai_provider_seeded, default_org, body
):
    auth_client.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-test"}, format="json"
    )
    auth_client.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-test-2"}, format="json"
    )

    response = auth_client.post(quickstart_apply_url, body, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    llm = LLMConfig.objects.get(custom_name="quickstart_openai_1")
    embedding = EmbeddingConfig.objects.get(custom_name="quickstart_openai_1")
    assert _default_ids(default_org) == {
        "agent_llm_config": llm.id,
        "flow_assistant_llm_config": llm.id,
        "cdt_llm_config": llm.id,
        "embedding_config": embedding.id,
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
    }


@pytest.mark.django_db
def test_post_apply_with_overwrite_replaces_chosen_quickstart_defaults(
    auth_client,
    quickstart_apply_url,
    quickstart_configs,
    chosen_defaults,
    default_org,
):
    llm, embedding = quickstart_configs

    response = auth_client.post(quickstart_apply_url, {"overwrite": True}, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _default_ids(default_org) == {
        "agent_llm_config": llm.id,
        "flow_assistant_llm_config": llm.id,
        "cdt_llm_config": llm.id,
        "embedding_config": embedding.id,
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
