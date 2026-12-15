import pytest
from ai_models.domain.specs import ModelKind
from ai_models.models import EmbeddingModel, LLMModel, OrganizationModelPolicy, Provider
from ai_models.repository import CatalogRepository
from ai_models.services.model_access import (
    CUSTOM_MODELS_NOT_ALLOWED,
    MODEL_NOT_ALLOWED,
    ModelAccessService,
)

from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

GPT_41 = {"provider": "openai", "model": "gpt-4.1"}
GPT_41_MINI = {"provider": "openai", "model": "gpt-4.1-mini"}
GEMINI_FLASH = {"provider": "gemini", "model": "gemini/gemini-2.5-flash"}
EMBEDDING_SMALL = {"provider": "openai", "model": "text-embedding-3-small"}
CLAUDE_HAIKU = {"provider": "anthropic", "model": "claude-haiku-4-5"}
# Only OpenAI models listed, custom models allowed: an Anthropic model is withheld.
OPENAI_ONLY = {"enabled_llm_models": [GPT_41], "custom_models_allowed": True}
WITH_CLAUDE_HAIKU = {"enabled_llm_models": [GPT_41, CLAUDE_HAIKU], "custom_models_allowed": True}


def _provider(name: str) -> Provider:
    return Provider.objects.get_or_create(name=name)[0]


def _builtin_llm(provider: str, name: str) -> LLMModel:
    return LLMModel.objects.get_or_create(
        org=None, is_custom=False, name=name, llm_provider=_provider(provider)
    )[0]


@pytest.fixture
def rows(acme):
    """Model rows by case name; each LLM row is looked up as an LLM, the embedding row as an embedding."""
    return {
        "gpt_41": _builtin_llm("openai", "gpt-4.1"),
        "gpt_41_mini": _builtin_llm("openai", "gpt-4.1-mini"),
        # A provider row under the catalog alias, with the model stored by its bare name.
        "gemini_flash_under_alias": LLMModel.objects.create(
            org=acme, is_custom=True, name="gemini-2.5-flash", llm_provider=_provider("google_ai")
        ),
        "custom_named_like_catalog": LLMModel.objects.create(
            org=acme, is_custom=True, name="gpt-4.1-mini", llm_provider=_provider("openai")
        ),
        "true_custom": LLMModel.objects.create(
            org=acme, is_custom=True, name="acme-fine-tune", llm_provider=_provider("openai")
        ),
        # OpenAI rows that litellm sends to Anthropic: a vendor-prefixed name, and a bare
        # name litellm knows as Anthropic's.
        "openai_row_routed_to_anthropic_prefixed": LLMModel.objects.create(
            org=acme, is_custom=True, name="anthropic/claude-haiku-4-5", llm_provider=_provider("openai")
        ),
        "openai_row_routed_to_anthropic_bare": LLMModel.objects.create(
            org=acme, is_custom=True, name="claude-haiku-4-5", llm_provider=_provider("openai")
        ),
        "builtin_left_catalog": _builtin_llm("openai", "gpt-retired-preview"),
        "embedding_small": EmbeddingModel.objects.get_or_create(
            org=None,
            is_custom=False,
            name="text-embedding-3-small",
            embedding_provider=_provider("openai"),
        )[0],
    }


NO_ROW = None
UNRESTRICTED = {}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("policy", "row", "expected"),
    [
        (NO_ROW, "gpt_41", None),
        (NO_ROW, "true_custom", None),
        (UNRESTRICTED, "gpt_41", None),
        ({"enabled_llm_models": [GPT_41]}, "gpt_41", None),
        ({"enabled_llm_models": [GPT_41]}, "gpt_41_mini", MODEL_NOT_ALLOWED),
        ({"enabled_llm_models": []}, "gpt_41", MODEL_NOT_ALLOWED),
        ({"enabled_llm_models": [GPT_41]}, "custom_named_like_catalog", MODEL_NOT_ALLOWED),
        ({"enabled_llm_models": [GPT_41_MINI]}, "custom_named_like_catalog", None),
        (
            {"enabled_llm_models": [GPT_41], "custom_models_allowed": True},
            "true_custom",
            None,
        ),
        ({"enabled_llm_models": [], "custom_models_allowed": False}, "true_custom", CUSTOM_MODELS_NOT_ALLOWED),
        ({"enabled_llm_models": [GEMINI_FLASH]}, "gemini_flash_under_alias", None),
        ({"enabled_llm_models": [GPT_41]}, "gemini_flash_under_alias", MODEL_NOT_ALLOWED),
        (OPENAI_ONLY, "openai_row_routed_to_anthropic_prefixed", MODEL_NOT_ALLOWED),
        (OPENAI_ONLY, "openai_row_routed_to_anthropic_bare", MODEL_NOT_ALLOWED),
        (WITH_CLAUDE_HAIKU, "openai_row_routed_to_anthropic_prefixed", None),
        (WITH_CLAUDE_HAIKU, "openai_row_routed_to_anthropic_bare", None),
        # A name litellm cannot route anywhere stays OpenAI's: only the switch decides.
        (OPENAI_ONLY, "true_custom", None),
        ({**OPENAI_ONLY, "custom_models_allowed": False}, "true_custom", CUSTOM_MODELS_NOT_ALLOWED),
        ({"enabled_llm_models": [GPT_41]}, "builtin_left_catalog", MODEL_NOT_ALLOWED),
        (UNRESTRICTED, "builtin_left_catalog", None),
        ({"enabled_llm_models": [], "enabled_embedding_models": [EMBEDDING_SMALL]}, "embedding_small", None),
        ({"enabled_llm_models": [EMBEDDING_SMALL], "enabled_embedding_models": []}, "embedding_small", MODEL_NOT_ALLOWED),
    ],
)
def test_block_reason(acme, rows, policy, row, expected):
    if policy is not NO_ROW:
        OrganizationModelPolicy.objects.create(org=acme, **policy)
    model = rows[row]
    kind = ModelKind.EMBEDDING if isinstance(model, EmbeddingModel) else ModelKind.LLM

    assert ModelAccessService().block_reason(kind, model, acme.pk) == expected


@pytest.mark.django_db
def test_block_reason_without_a_model_is_none(acme):
    OrganizationModelPolicy.objects.create(org=acme, enabled_llm_models=[])

    assert ModelAccessService().block_reason(ModelKind.LLM, None, acme.pk) is None


# An empty list allows no catalog model of its kind, a null one every catalog model.
@pytest.mark.django_db
@pytest.mark.parametrize(("enabled", "expected"), [([], MODEL_NOT_ALLOWED), (None, None)])
def test_enabled_list_decides_every_catalog_llm(acme, enabled, expected):
    OrganizationModelPolicy.objects.create(org=acme, enabled_llm_models=enabled, custom_models_allowed=False)
    repository = CatalogRepository.default()
    catalog = [
        (provider.name, model.name)
        for provider in repository.providers(ModelKind.LLM, include_deprecated=True)
        for model in repository.models(ModelKind.LLM, provider.name, include_deprecated=True)
    ]
    service = ModelAccessService()

    assert catalog
    assert {
        service.name_block_reason(ModelKind.LLM, provider, name, acme.pk, is_custom=False)
        for provider, name in catalog
    } == {expected}
    assert bool(service.offered_providers(ModelKind.LLM, acme.pk)) is (enabled is None)
    # The other kind's list is untouched.
    assert service.offered_providers(ModelKind.EMBEDDING, acme.pk)


@pytest.mark.django_db
def test_another_organization_policy_does_not_apply(acme, beta, rows):
    OrganizationModelPolicy.objects.create(org=beta, enabled_llm_models=[], custom_models_allowed=False)
    service = ModelAccessService()

    assert service.block_reason(ModelKind.LLM, rows["gpt_41"], acme.pk) is None
    assert service.custom_models_allowed(acme.pk) is True
    assert service.allowed_catalog_models(ModelKind.LLM, "openai", acme.pk) is None


@pytest.mark.django_db
def test_policy_loaded_once_per_org(acme, rows, django_assert_num_queries):
    OrganizationModelPolicy.objects.create(org=acme, enabled_llm_models=[GPT_41])
    gpt_41, gpt_41_mini = LLMModel.objects.select_related("llm_provider").filter(
        pk__in=[rows["gpt_41"].pk, rows["gpt_41_mini"].pk]
    ).order_by("name")
    service = ModelAccessService()

    with django_assert_num_queries(1):
        assert service.block_reason(ModelKind.LLM, gpt_41, acme.pk) is None
        assert service.block_reason(ModelKind.LLM, gpt_41_mini, acme.pk) == MODEL_NOT_ALLOWED
        assert service.custom_models_allowed(acme.pk) is True
        assert service.allowed_catalog_models(ModelKind.LLM, "openai", acme.pk) == {"gpt-4.1"}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("policy", "kind", "provider", "expected"),
    [
        (NO_ROW, ModelKind.LLM, "openai", None),
        (UNRESTRICTED, ModelKind.LLM, "openai", None),
        ({"enabled_embedding_models": []}, ModelKind.LLM, "openai", None),
        ({"enabled_llm_models": [GPT_41, GPT_41_MINI]}, ModelKind.LLM, "openai", {"gpt-4.1", "gpt-4.1-mini"}),
        ({"enabled_llm_models": [GPT_41_MINI, GEMINI_FLASH]}, ModelKind.LLM, "openai", {"gpt-4.1-mini"}),
        ({"enabled_llm_models": [GPT_41, GEMINI_FLASH]}, ModelKind.LLM, "google_ai", {"gemini/gemini-2.5-flash"}),
        ({"enabled_llm_models": [GPT_41]}, ModelKind.LLM, "anthropic", set()),
        ({"enabled_llm_models": []}, ModelKind.LLM, "openai", set()),
        ({"enabled_embedding_models": [EMBEDDING_SMALL]}, ModelKind.EMBEDDING, "openai", {"text-embedding-3-small"}),
    ],
)
def test_allowed_catalog_models(acme, policy, kind, provider, expected):
    if policy is not NO_ROW:
        OrganizationModelPolicy.objects.create(org=acme, **policy)

    assert ModelAccessService().allowed_catalog_models(kind, provider, acme.pk) == expected


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("policy", "expected"),
    [(NO_ROW, True), (UNRESTRICTED, True), ({"custom_models_allowed": False}, False)],
)
def test_custom_models_allowed(acme, policy, expected):
    if policy is not NO_ROW:
        OrganizationModelPolicy.objects.create(org=acme, **policy)

    assert ModelAccessService().custom_models_allowed(acme.pk) is expected
