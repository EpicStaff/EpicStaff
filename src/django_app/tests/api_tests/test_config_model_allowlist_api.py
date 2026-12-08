"""The organization's model policy on the config and custom-model write paths.

A config is refused on every write while its model is not allowed, reads back flagged
(`model_allowed`, first review reason) and can always be deleted. Custom model rows are
refused while the organization does not allow custom models; a custom row named like a
catalog model is judged by the lists. Quickstart refuses a blocked preset before
creating anything.
"""

import pytest
from ai_models.models import (
    EmbeddingConfig,
    EmbeddingModel,
    LLMConfig,
    LLMModel,
    OrganizationModelPolicy,
    Provider,
)
from ai_models.services.model_access import CUSTOM_MODELS_NOT_ALLOWED, MODEL_NOT_ALLOWED
from django.db import connection
from django.test.utils import CaptureQueriesContext
from tables.models.secret_models import Secret

from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.error_envelope import error_codes, error_text
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db

LLM = {
    "url": "/api/llm-configs/",
    "model_url": "/api/llm-models/",
    "config": LLMConfig,
    "model": LLMModel,
    "provider_field": "llm_provider",
    "enabled_field": "enabled_llm_models",
    # Catalog models of OpenAI: the first is blocked, the second allowed.
    "catalog_names": ("gpt-4o", "gpt-6-luna"),
}
EMBEDDING = {
    "url": "/api/embedding-configs/",
    "model_url": "/api/embedding-models/",
    "config": EmbeddingConfig,
    "model": EmbeddingModel,
    "provider_field": "embedding_provider",
    "enabled_field": "enabled_embedding_models",
    "catalog_names": ("text-embedding-3-small", "text-embedding-3-large"),
}


@pytest.fixture(params=[LLM, EMBEDDING], ids=["llm", "embedding"])
def kind(request):
    return request.param


@pytest.fixture
def client(org_client_as, admin_acme, acme):
    return org_client_as(admin_acme, acme)


def _provider(name="openai"):
    return Provider.objects.get_or_create(name=name)[0]


def _model(kind, name, **fields):
    return kind["model"].objects.create(name=name, **{kind["provider_field"]: _provider()}, **fields)


def _built_in(kind, name):
    return _model(kind, name, predefined=True)


def _config(kind, org, model, custom_name="config"):
    return kind["config"].objects.create(custom_name=custom_name, model=model, org=org)


def _allow_only_second_model(kind, org, **fields):
    """Restrict `org` to the kind's second catalog model; its first one is blocked."""
    allowed = {"provider": "openai", "model": kind["catalog_names"][1]}
    return OrganizationModelPolicy.objects.create(org=org, **{kind["enabled_field"]: [allowed]}, **fields)


def _refused_with(response, field, reason):
    return response.status_code == 400 and error_text(response.json()) == f"{field}: {reason}"


# ---- config writes ----


@pytest.mark.parametrize("by", ["id", "pair"])
def test_create_config_on_blocked_model_is_refused(client, acme, kind, by):
    _allow_only_second_model(kind, acme)
    blocked = _built_in(kind, kind["catalog_names"][0])
    body = (
        {"model": blocked.id}
        if by == "id"
        else {"provider": "openai", "model_name": kind["catalog_names"][0]}
    )

    response = client.post(kind["url"], {"custom_name": "config", **body}, format="json")

    assert _refused_with(response, "model", MODEL_NOT_ALLOWED), response.json()
    assert not kind["config"].objects.exists()


def test_create_config_on_allowed_model_succeeds(client, acme, kind):
    _allow_only_second_model(kind, acme)
    allowed = _built_in(kind, kind["catalog_names"][1])

    response = client.post(kind["url"], {"custom_name": "config", "model": allowed.id}, format="json")

    assert response.status_code == 201, response.json()
    assert response.json()["model_allowed"] is True


def test_a_config_without_a_model_is_not_blocked(client, acme, kind):
    OrganizationModelPolicy.objects.create(org=acme, **{kind["enabled_field"]: []})

    response = client.post(kind["url"], {"custom_name": "config"}, format="json")

    assert response.status_code == 201, response.json()
    assert response.json()["model_allowed"] is True


def test_another_orgs_policy_does_not_apply(client, beta, kind):
    OrganizationModelPolicy.objects.create(
        org=beta, custom_models_allowed=False, **{kind["enabled_field"]: []}
    )
    model = _built_in(kind, kind["catalog_names"][0])

    response = client.post(kind["url"], {"custom_name": "config", "model": model.id}, format="json")

    assert response.status_code == 201, response.json()
    assert response.json()["model_allowed"] is True


def test_update_other_field_of_blocked_config_is_refused(client, acme, kind):
    config = _config(kind, acme, _built_in(kind, kind["catalog_names"][0]))
    _allow_only_second_model(kind, acme)

    response = client.patch(f"{kind['url']}{config.id}/", {"custom_name": "renamed"}, format="json")

    assert _refused_with(response, "model", MODEL_NOT_ALLOWED), response.json()
    config.refresh_from_db()
    assert config.custom_name == "config"


def test_update_to_a_blocked_model_by_provider_and_name_is_refused(client, acme, kind):
    allowed = _built_in(kind, kind["catalog_names"][1])
    config = _config(kind, acme, allowed)
    _built_in(kind, kind["catalog_names"][0])
    _allow_only_second_model(kind, acme)

    response = client.patch(
        f"{kind['url']}{config.id}/",
        {"provider": "openai", "model_name": kind["catalog_names"][0]},
        format="json",
    )

    assert _refused_with(response, "model", MODEL_NOT_ALLOWED), response.json()
    config.refresh_from_db()
    assert config.model_id == allowed.id


def test_update_to_an_allowed_model_is_accepted(client, acme, kind):
    config = _config(kind, acme, _built_in(kind, kind["catalog_names"][0]))
    allowed = _built_in(kind, kind["catalog_names"][1])
    _allow_only_second_model(kind, acme)

    response = client.patch(f"{kind['url']}{config.id}/", {"model": allowed.id}, format="json")

    assert response.status_code == 200, response.json()
    config.refresh_from_db()
    assert config.model_id == allowed.id


def test_delete_blocked_config_is_allowed(client, acme, kind):
    config = _config(kind, acme, _built_in(kind, kind["catalog_names"][0]))
    _allow_only_second_model(kind, acme)

    response = client.delete(f"{kind['url']}{config.id}/")

    assert response.status_code == 204
    assert not kind["config"].objects.filter(pk=config.pk).exists()


# ---- config reads ----


def test_blocked_config_reports_review_reason_and_flag(client, acme, kind):
    blocked = _config(kind, acme, _built_in(kind, kind["catalog_names"][0]), custom_name="blocked")
    allowed = _config(kind, acme, _built_in(kind, kind["catalog_names"][1]), custom_name="allowed")
    _allow_only_second_model(kind, acme)

    blocked_body = client.get(f"{kind['url']}{blocked.id}/").json()
    allowed_body = client.get(f"{kind['url']}{allowed.id}/").json()

    assert blocked_body["model_allowed"] is False
    assert blocked_body["needs_review"] is True
    assert blocked_body["review_reasons"][0] == MODEL_NOT_ALLOWED
    assert allowed_body["model_allowed"] is True
    assert MODEL_NOT_ALLOWED not in allowed_body["review_reasons"]


def test_config_list_loads_policy_once(client, acme, kind):
    for number in range(5):
        _config(kind, acme, _built_in(kind, f"{kind['catalog_names'][0]}-{number}"), f"config-{number}")
    _allow_only_second_model(kind, acme)

    with CaptureQueriesContext(connection) as queries:
        response = client.get(kind["url"])

    assert response.status_code == 200
    assert len(response.json()["results"]) == 5
    assert all(row["model_allowed"] is False for row in response.json()["results"])
    policy_reads = [query for query in queries.captured_queries if "organizationmodelpolicy" in query["sql"]]
    assert len(policy_reads) == 1


# ---- custom model rows ----


def _model_body(kind, name):
    return {"name": name, kind["provider_field"]: _provider().id}


def test_same_name_custom_row_is_blocked(client, acme, kind):
    # Custom models are allowed, so the row is created; named like a blocked catalog
    # model, it is judged by the lists and cannot carry a config.
    _allow_only_second_model(kind, acme)
    created = client.post(kind["model_url"], _model_body(kind, kind["catalog_names"][0]), format="json")
    assert created.status_code == 201, created.json()

    response = client.post(
        kind["url"], {"custom_name": "config", "model": created.json()["id"]}, format="json"
    )

    assert _refused_with(response, "model", MODEL_NOT_ALLOWED), response.json()
    assert not kind["config"].objects.exists()


def test_custom_model_create_refused_when_switch_off(client, acme, kind):
    OrganizationModelPolicy.objects.create(org=acme, custom_models_allowed=False)

    response = client.post(kind["model_url"], _model_body(kind, "my-fine-tune"), format="json")

    assert _refused_with(response, "name", CUSTOM_MODELS_NOT_ALLOWED), response.json()
    assert not kind["model"].objects.filter(name="my-fine-tune").exists()


def test_custom_model_rename_refused_when_switch_off(client, acme, kind):
    custom = _model(kind, "my-fine-tune", is_custom=True, org=acme)
    OrganizationModelPolicy.objects.create(org=acme, custom_models_allowed=False)

    renamed = client.patch(f"{kind['model_url']}{custom.id}/", {"name": "renamed"}, format="json")
    hidden = client.patch(f"{kind['model_url']}{custom.id}/", {"is_visible": False}, format="json")

    assert _refused_with(renamed, "name", CUSTOM_MODELS_NOT_ALLOWED), renamed.json()
    # A change that keeps the name and provider is not a new custom model.
    assert hidden.status_code == 200, hidden.json()
    custom.refresh_from_db()
    assert (custom.name, custom.is_visible) == ("my-fine-tune", False)


def test_custom_model_delete_allowed_when_switch_off(client, acme, kind):
    custom = _model(kind, "my-fine-tune", is_custom=True, org=acme)
    OrganizationModelPolicy.objects.create(org=acme, custom_models_allowed=False)

    response = client.delete(f"{kind['model_url']}{custom.id}/")

    assert response.status_code == 204
    assert not kind["model"].objects.filter(pk=custom.pk).exists()


def test_config_naming_a_new_custom_model_refused_when_switch_off(client, acme, kind):
    _provider()
    OrganizationModelPolicy.objects.create(org=acme, custom_models_allowed=False)

    response = client.post(
        kind["url"],
        {"custom_name": "config", "provider": "openai", "model_name": "my-fine-tune"},
        format="json",
    )

    assert _refused_with(response, "model", CUSTOM_MODELS_NOT_ALLOWED), response.json()
    assert not kind["model"].objects.filter(name="my-fine-tune").exists()
    assert not kind["config"].objects.exists()


# litellm sends both names on an OpenAI row to Anthropic, whose model the policy withholds.
@pytest.mark.parametrize("model_name", ["anthropic/claude-haiku-4-5", "claude-haiku-4-5"])
def test_config_naming_an_openai_model_routed_to_a_withheld_model_is_refused(client, acme, model_name):
    _provider()
    OrganizationModelPolicy.objects.create(
        org=acme,
        granted_llm_models=[{"provider": "openai", "model": "gpt-4.1"}],
        enabled_llm_models=[{"provider": "openai", "model": "gpt-4.1"}],
        custom_models_allowed=True,
    )

    response = client.post(
        LLM["url"],
        {"custom_name": "config", "provider": "openai", "model_name": model_name},
        format="json",
    )

    assert _refused_with(response, "model", MODEL_NOT_ALLOWED), response.json()
    assert not LLMConfig.objects.exists()
    assert not LLMModel.objects.filter(name=model_name).exists()


# ---- quickstart ----


@pytest.mark.parametrize("blocked_field", ["enabled_llm_models", "enabled_embedding_models"])
def test_quickstart_refused_when_preset_blocked(client, acme, blocked_field):
    _provider()
    OrganizationModelPolicy.objects.create(org=acme, **{blocked_field: []})

    response = client.post("/api/quickstart/", {"provider": "openai", "api_key": "sk-test"}, format="json")

    assert response.status_code == 400, response.json()
    assert error_codes(response.json()) == ["quickstart_refused"]
    assert MODEL_NOT_ALLOWED in error_text(response.json())
    assert not LLMConfig.objects.exists()
    assert not EmbeddingConfig.objects.exists()
    assert not Secret.objects.filter(org=acme).exists()
