"""The read-only model catalog endpoints the config form reads.

The catalog is the same for every organization and holds no tenant data; the gate is
`llm_configs` read in the active organization (every content test below reads as a viewer). The model list also offers the active
organization's own custom models, never another organization's.
"""

from datetime import UTC, datetime

import pytest
from ai_models.domain.specs import ModelKind
from ai_models.models import EmbeddingModel, LLMModel, OrganizationModelPolicy, Provider
from ai_models.repository import CatalogRepository
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rbac.models.enums import Permission, ResourceType
from rest_framework import status

from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.error_envelope import details_by_attr, error_codes, error_text

pytestmark = pytest.mark.django_db

PROVIDERS = reverse("ai-models-providers")
MODELS = reverse("ai-models-models")
SCHEMAS = reverse("ai-models-schemas")

ENDPOINT_QUERIES = [
    (PROVIDERS, {"kind": "llm"}),
    (MODELS, {"kind": "llm", "provider": "openai"}),
    (SCHEMAS, {"kind": "llm", "provider": "openai", "model": "gpt-4o"}),
]


@pytest.fixture
def viewer_client(org_client_as, viewer_only, acme):
    return org_client_as(viewer_only, acme)


@pytest.mark.parametrize(("url", "query"), ENDPOINT_QUERIES)
def test_a_role_without_llm_configs_read_is_refused(custom_role_member, org_client_as, acme, url, query):
    user = custom_role_member(acme, {ResourceType.FLOWS: Permission.READ}, "flows-reader")

    assert org_client_as(user, acme).get(url, query).status_code == status.HTTP_403_FORBIDDEN


DECISION_PROVIDERS = {
    "azure_ai",
    "bespoke",
    "cloudflare",
    "databricks",
    "fireworks_ai",
    "gemini",
    "laya",
    "openai",
    "perplexity",
    "strands_decider",
    "typesafe",
    "vercel_ai_gateway",
}


def test_decision_providers_are_the_twelve_we_can_call_then_the_llm_option(viewer_client):
    response = viewer_client.get(PROVIDERS, {"kind": "decision"})

    assert response.status_code == status.HTTP_200_OK, response.content
    *providers, llm_option = response.json()
    # nace has catalog models but LiteLLM cannot call it.
    assert {provider["name"] for provider in providers} == DECISION_PROVIDERS
    assert len(providers) == 12
    for provider in providers:
        assert provider["links_llm_config"] is False
        assert provider["custom_models"] is False
        assert provider["custom_models_allowed"] is False
    assert (llm_option["name"], llm_option["label"]) == ("llm", "LLM")
    assert llm_option["links_llm_config"] is True
    assert llm_option["recommended"] is False
    assert llm_option["custom_models"] is False
    assert llm_option["custom_models_allowed"] is False


def test_decision_models_are_listed_per_provider_without_custom_ones(viewer_client, acme):
    _custom_model(LLMModel, acme, "openai", "acme-fine-tune")

    typesafe = viewer_client.get(MODELS, {"kind": "decision", "provider": "typesafe"})
    assert typesafe.status_code == status.HTTP_200_OK, typesafe.content
    assert {"typesafe/jev-1.13.0", "typesafe/jev-1.14.0"} <= {
        model["name"] for model in typesafe.json()
    }
    assert _names(viewer_client, "decision", "openai") == ["gpt-6-luna"]
    assert _names(viewer_client, "decision", "llm") == []


@pytest.mark.parametrize(
    ("kind", "model", "required"),
    [
        ("decision", "cloudflare/clef", ["base_url"]),
        ("llm", "@cf/meta/llama-2-7b-chat-fp16", []),
    ],
)
def test_cloudflare_needs_a_base_url_for_decisions_only(viewer_client, kind, model, required):
    response = viewer_client.get(SCHEMAS, {"kind": kind, "provider": "cloudflare", "model": model})

    assert response.status_code == status.HTTP_200_OK, response.content
    connection_schema = response.json()["connection"]
    assert "base_url" in connection_schema["properties"]
    assert connection_schema.get("required", []) == required


def test_a_decision_model_has_no_settings(viewer_client):
    response = viewer_client.get(
        SCHEMAS, {"kind": "decision", "provider": "openai", "model": "gpt-6-luna"}
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    body = response.json()
    assert body["parameters"]["properties"] == {}
    assert body["defaults"] == {}


def test_providers_list_shape_and_recommended_first(viewer_client):
    providers = viewer_client.get(PROVIDERS, {"kind": "llm"}).json()

    openai = next(provider for provider in providers if provider["name"] == "openai")
    # The secret's label and help text are form wording: only their presence is pinned.
    label, help_text = openai.pop("main_secret_label"), openai.pop("main_secret_help_text")
    assert label and help_text
    assert openai == {
        "name": "openai",
        "label": "OpenAI",
        "recommended": True,
        "custom_models": True,
        "custom_models_allowed": True,
        "links_llm_config": False,
    }
    recommended = [provider["recommended"] for provider in providers]
    assert recommended == sorted(recommended, reverse=True)


def test_embedding_lists_only_providers_that_run_embeddings(viewer_client):
    providers = viewer_client.get(PROVIDERS, {"kind": "embedding"}).json()

    names = {provider["name"] for provider in providers}
    # openai runs both kinds, voyage only embeddings.
    assert {"openai", "voyage"} <= names
    # LLM-only providers; novita even has embedding models in the catalog.
    assert not names & {"anthropic", "groq", "novita"}


def test_models_are_searchable(viewer_client):
    response = viewer_client.get(MODELS, {"kind": "llm", "provider": "openai", "search": "GPT-4O-MINI"})

    body = response.json()
    assert len(body) >= 1
    assert all("gpt-4o-mini" in model["name"] for model in body)


def test_models_list_every_model_of_a_large_provider(viewer_client):
    expected = [model.name for model in CatalogRepository.default().models(ModelKind.LLM, "fireworks_ai")]

    body = viewer_client.get(MODELS, {"kind": "llm", "provider": "fireworks_ai"}).json()

    assert len(expected) > 50
    assert [model["name"] for model in body] == expected


def test_schemas_return_parameters_connection_and_defaults(viewer_client):
    body = viewer_client.get(SCHEMAS, {"kind": "llm", "provider": "openai", "model": "gpt-4o"}).json()

    assert set(body) == {"parameters", "connection", "defaults"}
    assert body["parameters"]["additionalProperties"] is False
    assert body["parameters"]["properties"]["max_tokens"]["maximum"] == 16384
    assert "base_url" in body["connection"]["properties"]
    assert body["defaults"]["temperature"] == 0.7


def test_schemas_offer_prompt_caching_as_an_advanced_switch_only_where_the_model_takes_it(viewer_client):
    claude = viewer_client.get(SCHEMAS, {"kind": "llm", "provider": "anthropic", "model": "claude-sonnet-4-5"})
    gpt = viewer_client.get(SCHEMAS, {"kind": "llm", "provider": "openai", "model": "gpt-4o"})

    assert claude.status_code == 200
    prompt_caching = claude.json()["parameters"]["properties"]["cache_control"]
    assert prompt_caching["type"] == ["boolean", "null"]
    assert (prompt_caching["x-widget"], prompt_caching["x-group"]) == ("toggle", "advanced")
    assert "cache_control" not in gpt.json()["parameters"]["properties"]

def test_schemas_for_an_unknown_model_return_the_common_list(viewer_client):
    body = viewer_client.get(SCHEMAS, {"kind": "llm", "provider": "openai", "model": "my-fine-tune"}).json()

    common = CatalogRepository.default().provider("openai").common_parameters[ModelKind.LLM]
    assert list(body["parameters"]["properties"]) == list(common)


def test_provider_rows_filter_by_kind_through_the_catalog(viewer_client):
    for name in ("openai", "google_ai", "voyage", "anthropic", "novita", "elevenlabs"):
        Provider.objects.create(name=name)

    def names(model_type):
        response = viewer_client.get("/api/providers/", {"model_type": model_type, "limit": 100})
        body = response.json()
        return {row["name"] for row in body.get("results", body)}

    # A row stored under an alias (google_ai for gemini) is one of the catalog's providers;
    # voyage runs only embeddings, and novita has embedding models but runs only LLMs.
    assert names("embedding") == {"openai", "google_ai", "voyage"}
    assert names("llm") == {"openai", "google_ai", "anthropic", "novita"}


def _custom_model(model_class, org, provider_name, name, **fields):
    provider_field = "llm_provider" if model_class is LLMModel else "embedding_provider"
    provider, _ = Provider.objects.get_or_create(name=provider_name)
    return model_class.objects.create(org=org, name=name, is_custom=True, **{provider_field: provider}, **fields)


def _names(client, kind, provider, **query):
    return [model["name"] for model in client.get(MODELS, {"kind": kind, "provider": provider, **query}).json()]


@pytest.mark.parametrize(("model_class", "kind"), [(LLMModel, "llm"), (EmbeddingModel, "embedding")])
def test_models_list_the_orgs_custom_models_first(viewer_client, acme, model_class, kind):
    _custom_model(model_class, acme, "openai", "zeta-fine-tune")
    _custom_model(model_class, acme, "openai", "alpha-fine-tune")
    # The catalog follows, unchanged.
    catalog = [model.name for model in CatalogRepository.default().models(ModelKind(kind), "openai")]

    body = viewer_client.get(MODELS, {"kind": kind, "provider": "openai"}).json()

    assert body[:2] == [
        {
            "name": name,
            "recommended": False,
            "deprecation_date": None,
            "limits": {},
            "custom": True,
            "is_favorite": False,
        }
        for name in ("alpha-fine-tune", "zeta-fine-tune")
    ]
    assert [model["name"] for model in body[2:]] == catalog
    assert all(model["custom"] is False for model in body[2:])


def test_models_never_list_another_orgs_custom_models(viewer_client, acme, beta):
    _custom_model(LLMModel, acme, "openai", "acme-fine-tune")
    _custom_model(LLMModel, beta, "openai", "beta-fine-tune")

    names = _names(viewer_client, "llm", "openai")

    assert "acme-fine-tune" in names
    assert "beta-fine-tune" not in names


def test_models_leave_out_hidden_custom_models(viewer_client, acme):
    _custom_model(LLMModel, acme, "openai", "hidden-fine-tune", is_visible=False)

    assert "hidden-fine-tune" not in _names(viewer_client, "llm", "openai")


def test_search_matches_part_of_a_custom_name_ignoring_case(viewer_client, acme):
    _custom_model(LLMModel, acme, "openai", "Weather-Fine-Tune")
    _custom_model(LLMModel, acme, "openai", "billing-fine-tune")

    body = viewer_client.get(MODELS, {"kind": "llm", "provider": "openai", "search": "WEATHER"}).json()

    assert [model["name"] for model in body if model["custom"]] == ["Weather-Fine-Tune"]


def _custom_names(client, kind, provider):
    body = client.get(MODELS, {"kind": kind, "provider": provider}).json()
    return [model["name"] for model in body if model["custom"]]


# aleph_alpha takes custom models and its rows may be stored under its alias `aleph-alpha`.
@pytest.mark.parametrize("stored_provider", ["aleph_alpha", "aleph-alpha"])
def test_custom_models_are_listed_under_the_provider_name_and_its_alias(viewer_client, acme, stored_provider):
    _custom_model(LLMModel, acme, stored_provider, "luminous-tune")

    assert _custom_names(viewer_client, "llm", "aleph_alpha") == ["luminous-tune"]


def test_custom_models_stored_under_a_provider_alias_are_listed_once(viewer_client, acme):
    _custom_model(LLMModel, acme, "aleph-alpha", "luminous-tune")
    _custom_model(LLMModel, acme, "aleph_alpha", "luminous-tune")

    assert _custom_names(viewer_client, "llm", "aleph_alpha") == ["luminous-tune"]


def test_a_custom_row_naming_a_catalog_model_is_listed_once_as_the_catalog_model(viewer_client, acme):
    # Stored provider-prefixed, it is the catalog's gpt-4o under LiteLLM's lookup name.
    _custom_model(LLMModel, acme, "openai", "openai/gpt-4o")

    body = viewer_client.get(MODELS, {"kind": "llm", "provider": "openai", "search": "gpt-4o"}).json()

    assert [model for model in body if model["custom"]] == []
    assert [model["name"] for model in body].count("gpt-4o") == 1


def test_a_custom_row_naming_a_deprecated_catalog_model_is_not_listed(viewer_client, acme):
    today = datetime.now(UTC).date()
    deprecated = next(
        model.name
        for model in CatalogRepository.default().models(ModelKind.LLM, "openai", include_deprecated=True)
        if model.deprecation_date is not None and model.deprecation_date < today
    )
    _custom_model(LLMModel, acme, "openai", deprecated)

    assert deprecated not in _names(viewer_client, "llm", "openai", search=deprecated)


def test_a_provider_without_custom_models_lists_only_its_catalog(viewer_client, acme):
    _custom_model(LLMModel, acme, "google_ai", "my-gemini-tune")

    body = viewer_client.get(MODELS, {"kind": "llm", "provider": "gemini"}).json()

    assert body
    assert all(model["custom"] is False for model in body)



# ---- the organization's model policy ----

CLAUDE_OPUS = {"provider": "anthropic", "model": "claude-opus-5-5"}
GEMINI_FLASH = {"provider": "gemini", "model": "gemini/gemini-2.5-flash"}


def _providers(client, kind="llm"):
    return {provider["name"]: provider for provider in client.get(PROVIDERS, {"kind": kind}).json()}


def test_models_lists_only_allowed(viewer_client, acme):
    OrganizationModelPolicy.objects.create(org=acme, enabled_llm_models=[CLAUDE_OPUS, GEMINI_FLASH])

    assert _names(viewer_client, "llm", "anthropic") == ["claude-opus-5-5"]
    # Asked for under the provider's alias, the canonical entry still matches.
    assert _names(viewer_client, "llm", "google_ai") == ["gemini/gemini-2.5-flash"]
    assert _names(viewer_client, "llm", "openai") == []


# acme without a row, and with a row restricting nothing; beta's policy must not leak into acme.
@pytest.mark.parametrize("acme_policy", [None, {}])
def test_models_unfiltered_without_policy(viewer_client, acme, beta, acme_policy):
    OrganizationModelPolicy.objects.create(org=beta, enabled_llm_models=[], custom_models_allowed=False)
    if acme_policy is not None:
        OrganizationModelPolicy.objects.create(org=acme, **acme_policy)
    _custom_model(LLMModel, acme, "openai", "acme-fine-tune")
    catalog = [model.name for model in CatalogRepository.default().models(ModelKind.LLM, "openai")]

    assert _names(viewer_client, "llm", "openai") == ["acme-fine-tune", *catalog]
    assert "gemini" in _providers(viewer_client)


@pytest.mark.parametrize(("model_class", "kind"), [(LLMModel, "llm"), (EmbeddingModel, "embedding")])
def test_custom_models_hidden_when_switch_off(viewer_client, acme, model_class, kind):
    OrganizationModelPolicy.objects.create(org=acme, custom_models_allowed=False)
    _custom_model(model_class, acme, "openai", "acme-fine-tune")
    catalog = [model.name for model in CatalogRepository.default().models(ModelKind(kind), "openai")]

    assert _names(viewer_client, kind, "openai") == catalog


def test_provider_with_nothing_allowed_is_hidden(viewer_client, acme):
    OrganizationModelPolicy.objects.create(
        org=acme, enabled_llm_models=[CLAUDE_OPUS], custom_models_allowed=False
    )

    assert list(_providers(viewer_client)) == ["anthropic"]


JEV_114 = {"provider": "typesafe", "model": "typesafe/jev-1.14.0"}


def test_a_decision_limit_hides_blocked_models_and_empty_providers(viewer_client, acme):
    OrganizationModelPolicy.objects.create(org=acme, enabled_decision_models=[JEV_114])

    # openai takes custom LLM models; a decision provider never does, so nothing keeps it.
    assert list(_providers(viewer_client, "decision")) == ["typesafe", "llm"]
    assert _names(viewer_client, "decision", "typesafe") == ["typesafe/jev-1.14.0"]
    assert _names(viewer_client, "decision", "openai") == []
    assert "openai" in _providers(viewer_client, "llm")


def test_the_llm_option_is_hidden_when_the_organization_forbids_it(viewer_client, acme):
    OrganizationModelPolicy.objects.create(org=acme, system_one_llm_allowed=False)

    assert set(_providers(viewer_client, "decision")) == DECISION_PROVIDERS


def test_provider_kept_when_only_custom_models_possible(viewer_client, acme):
    OrganizationModelPolicy.objects.create(org=acme, enabled_llm_models=[CLAUDE_OPUS])

    providers = _providers(viewer_client)

    # openai has no allowed catalog model but takes custom ones; gemini takes none.
    assert providers["openai"]["custom_models_allowed"] is True
    assert "anthropic" in providers
    assert "gemini" not in providers


@pytest.mark.parametrize("switch", [True, False])
def test_providers_carry_custom_models_allowed(viewer_client, acme, switch):
    OrganizationModelPolicy.objects.create(org=acme, custom_models_allowed=switch)

    providers = _providers(viewer_client)

    assert providers["openai"]["custom_models_allowed"] is switch
    assert providers["anthropic"]["custom_models_allowed"] is False
    # aleph_alpha offers only custom models: nothing to pick once they are off.
    assert ("aleph_alpha" in providers) is switch


@pytest.mark.parametrize(("url", "query"), ENDPOINT_QUERIES[:2])
def test_picker_reads_the_policy_once_per_request(viewer_client, acme, url, query):
    OrganizationModelPolicy.objects.create(org=acme, enabled_llm_models=[CLAUDE_OPUS])

    with CaptureQueriesContext(connection) as queries:
        response = viewer_client.get(url, query)

    assert response.status_code == status.HTTP_200_OK
    policy_reads = [
        captured for captured in queries.captured_queries if "organizationmodelpolicy" in captured["sql"]
    ]
    assert len(policy_reads) == 1
