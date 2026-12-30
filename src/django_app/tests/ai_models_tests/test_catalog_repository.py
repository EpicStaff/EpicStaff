from dataclasses import replace
from datetime import date

import pytest
from ai_models.domain.specs import ModelKind, VoiceModelsSpec, VoiceModelSpec
from ai_models.repository import CatalogRepository

from tests.ai_models_tests.factories import make_model, make_provider, make_runtime_catalog


@pytest.fixture
def repository():
    return CatalogRepository(make_runtime_catalog())


def _names(items):
    return [item.name for item in items]


def test_providers_lists_runnable_providers_recommended_first_then_by_label(repository):
    # Left out: watsonx (no model, no custom models), legacy_ai (only a deprecated
    # model), mystery (no ProviderSpec) and voyage (does not run llm).
    assert _names(repository.providers(ModelKind.LLM)) == [
        "anthropic",
        "openai",
        "bedrock",
        "ollama",
    ]


def test_providers_include_one_with_only_deprecated_models_on_request(repository):
    names = _names(repository.providers(ModelKind.LLM, include_deprecated=True))

    assert sorted(names) == ["anthropic", "bedrock", "legacy_ai", "ollama", "openai"]


def test_models_are_recommended_first_then_by_name_and_deprecated_only_on_request(repository):
    assert _names(repository.models(ModelKind.LLM, "openai")) == ["gpt-4o", "gpt-4o-mini", "gpt-7"]
    assert _names(repository.models(ModelKind.LLM, "openai", include_deprecated=True)) == [
        "gpt-4o",
        "gpt-3.5-turbo-0301",
        "gpt-4o-mini",
        "gpt-7",
    ]


@pytest.mark.parametrize(
    ("kind", "provider", "model_name", "expected"),
    [
        (ModelKind.LLM, "openai", "gpt-4o-mini", ("max_tokens", "temperature")),
        # A custom model gets the provider's common list.
        (ModelKind.LLM, "openai", "my-fine-tune", ("temperature", "max_tokens", "seed")),
        # The provider no longer runs embedding: the common list, not the model's own.
        (ModelKind.EMBEDDING, "bedrock", "amazon.titan-embed", ("dimensions",)),
        (ModelKind.LLM, "mystery", "mystery-1", ()),
    ],
)
def test_parameter_names(repository, kind, provider, model_name, expected):
    assert repository.parameter_names(kind, provider, model_name) == expected


@pytest.fixture
def aliased_repository():
    catalog = make_runtime_catalog()
    providers = {
        **catalog.providers,
        "anthropic": replace(catalog.providers["anthropic"], aliases=("anthropic_ai",)),
    }
    return CatalogRepository(replace(catalog, providers=providers))


def test_every_lookup_by_provider_takes_an_alias(aliased_repository):
    assert aliased_repository.provider("anthropic_ai").name == "anthropic"
    assert _names(aliased_repository.models(ModelKind.LLM, "anthropic_ai")) == ["claude-sonnet"]
    assert aliased_repository.model(ModelKind.LLM, "anthropic_ai", "claude-sonnet").provider == "anthropic"
    assert aliased_repository.parameter("temperature", "anthropic_ai").maximum == 1
    assert aliased_repository.parameter_names(ModelKind.LLM, "anthropic_ai", "claude-sonnet") == (
        "max_tokens",
        "temperature",
        "top_p",
    )
    # A custom model of the aliased provider gets the provider's common list.
    assert aliased_repository.parameter_names(ModelKind.LLM, "anthropic_ai", "claude-custom") == (
        "temperature",
        "top_p",
        "max_tokens",
    )


@pytest.mark.parametrize(
    ("provider", "stored_name", "expected"),
    [
        # A seed row stored `<provider>/<bare key>` where the catalog key is bare.
        ("anthropic", "anthropic/claude-sonnet", "claude-sonnet"),
        ("anthropic_ai", "anthropic/claude-sonnet", "claude-sonnet"),
        ("anthropic", " claude-sonnet ", "claude-sonnet"),
        # `openai/gpt-4o` on an Anthropic row is an Anthropic model id, not OpenAI's gpt-4o.
        ("anthropic", "openai/gpt-4o", None),
    ],
)
def test_model_matches_a_stored_name_the_way_litellm_looks_it_up(
    aliased_repository, provider, stored_name, expected
):
    model = aliased_repository.model(ModelKind.LLM, provider, stored_name)

    assert (model and model.name) == expected


def test_a_provider_registered_only_for_decisions_is_unknown_for_llms():
    # Otherwise the LLM limit would judge a custom OpenAI model of this name as the gateway's.
    provider, name = "vercel_ai_gateway", "vercel_ai_gateway/openai/gpt-4o"
    catalog = make_runtime_catalog()
    gateway = make_provider(name=provider, kinds=(ModelKind.DECISION,), custom_models=False)
    models = {
        kind: {
            **catalog.models.get(kind, {}),
            provider: {name: make_model(name=name, provider=provider, kind=kind)},
        }
        for kind in (ModelKind.LLM, ModelKind.DECISION)
    }
    repository = CatalogRepository(
        replace(catalog, providers={**catalog.providers, provider: gateway}, models=models)
    )

    assert repository.models(ModelKind.LLM, provider, include_deprecated=True) == []
    assert repository.model(ModelKind.LLM, provider, name) is None
    assert _names(repository.models(ModelKind.DECISION, provider)) == [name]


def test_a_voice_default_past_its_shutdown_date_is_replaced_by_the_first_offered_model():
    past, future = date(2020, 1, 1), date(2999, 1, 1)
    voice_models = VoiceModelsSpec(
        models=(
            VoiceModelSpec("voice-1", past),
            VoiceModelSpec("voice-2", future),
            VoiceModelSpec("voice-3", None),
            VoiceModelSpec("voice-4", past),
        ),
        default_model="voice-4",
        transcription_models=(
            VoiceModelSpec("listener-1", None),
            VoiceModelSpec("listener-2", past),
            VoiceModelSpec("listener-3", None),
        ),
        default_transcription_model="listener-2",
    )
    catalog = replace(make_runtime_catalog(), voice_models={"openai": voice_models})

    offered = CatalogRepository(catalog).voice_models("openai")

    assert offered.default_model == "voice-2"
    assert offered.default_transcription_model == "listener-1"


def test_committed_catalog_resolves_database_provider_names():
    repository = CatalogRepository.default()

    assert repository.provider("google_ai").name == "gemini"
    assert repository.provider("together-ai").name == "together_ai"


@pytest.mark.parametrize(
    ("provider", "stored_name", "expected"),
    [
        # The catalog key is prefixed, the stored name is bare.
        ("google_ai", "gemini-2.5-flash", "gemini/gemini-2.5-flash"),
        ("vertex_ai", "vertex_ai/gemini-2.5-flash", "gemini-2.5-flash"),
    ],
)
def test_committed_catalog_matches_stored_names_in_either_form(provider, stored_name, expected):
    model = CatalogRepository.default().model(ModelKind.LLM, provider, stored_name)

    assert model is not None and model.name == expected
