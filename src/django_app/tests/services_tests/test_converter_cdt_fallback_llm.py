"""The classification decision table's fallback LLM config in the session payload.

A usable fallback travels next to the prompts; an unusable one is dropped with a warning
and never stops the run.
"""

import pytest
from ai_models.services.org_default_model_resolver import OrgDefaultModelResolver
from ai_models.models import LLMConfig, LLMModel, Provider
from tables.models import ClassificationDecisionTableNode, Graph, Secret
from tables.models.graph_models import ClassificationDecisionTablePrompt
from tables.services.converter_service import ConverterService
from tables.services.secrets import secret_resolver, secret_service
from utils.graph_utils import NodeNameResolver

from tests.rbac_cross_org_fixtures import acme, beta  # noqa: F401


@pytest.fixture
def openai_provider(db):
    provider, _ = Provider.objects.get_or_create(name="openai")
    return provider


def make_llm_config(org, provider, name: str, model_name: str, key: str) -> LLMConfig:
    return LLMConfig.objects.create(
        custom_name=name,
        model=LLMModel.objects.create(name=model_name, llm_provider=provider),
        org=org,
        api_key_secret=secret_service.create(text=key, org=org, name=f"{name}-key"),
    )


@pytest.fixture
def primary_config(acme, openai_provider):  # noqa: F811
    return make_llm_config(acme, openai_provider, "Primary", "gpt-4o", "sk-primary")


@pytest.fixture
def fallback_config(acme, openai_provider):  # noqa: F811
    return make_llm_config(acme, openai_provider, "Backup", "gpt-3.5-turbo", "sk-fallback")


@pytest.fixture
def node(acme, primary_config, fallback_config):  # noqa: F811
    node = ClassificationDecisionTableNode.objects.create(
        graph=Graph.objects.create(name="cdt-fallback", org=acme),
        default_llm_config=primary_config,
        fallback_llm_config=fallback_config,
    )
    ClassificationDecisionTablePrompt.objects.create(
        cdt_node=node, prompt_key="classify", prompt_text="Classify {text}"
    )
    return node


def convert(node, **kwargs):
    node = ClassificationDecisionTableNode.objects.select_related(
        "default_llm_config__model__llm_provider", "fallback_llm_config__model__llm_provider"
    ).get(pk=node.pk)
    return ConverterService().convert_classification_decision_table_node_to_pydantic(
        node,
        resolver=NodeNameResolver(graph_id=node.graph_id),
        graph_id=node.graph_id,
        default_model_resolver=OrgDefaultModelResolver(None, roles=()),
        **kwargs,
    )


@pytest.mark.django_db
def test_usable_fallback_is_converted_next_to_the_prompts(node, fallback_config):
    data = convert(node)

    assert data.fallback_llm_config_id == fallback_config.pk
    assert data.fallback_llm.provider == "openai"
    assert data.fallback_llm.config.model == "gpt-3.5-turbo"
    assert data.fallback_llm.config.custom_name == "Backup"
    assert data.fallback_llm.config.api_key_secret_id == fallback_config.api_key_secret_id
    assert data.fallback_llm_warning is None
    assert "sk-fallback" not in data.model_dump_json()
    assert data.prompts["classify"].llm_data.config.model == "gpt-4o"


def remove_model(config: LLMConfig) -> None:
    config.model = None
    config.save()


def break_secret(config: LLMConfig) -> None:
    Secret.objects.filter(pk=config.api_key_secret_id).update(value="not-a-ciphertext")


def header_marker_names_a_missing_secret(config: LLMConfig) -> None:
    config.extra_headers = {"X-Tenant": "epicstaff_secret(NOT_IN_THIS_ORG)"}
    config.save()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("break_fallback", "reason"),
    [
        pytest.param(remove_model, "no model", id="no-model"),
        pytest.param(break_secret, "SecretResolutionError", id="secret-does-not-resolve"),
        pytest.param(
            header_marker_names_a_missing_secret,
            "SecretResolutionError",
            id="header-marker-names-a-missing-secret",
        ),
    ],
)
def test_unusable_fallback_is_dropped_with_a_warning_and_the_run_still_publishes(
    node, fallback_config, break_fallback, reason
):
    break_fallback(fallback_config)

    data = convert(node)
    # The secret resolution the run's publish applies to the payload.
    secret_resolver.resolve_payload(payload=data, org_id=node.graph.org_id)

    assert data.fallback_llm is None
    assert "Backup" in data.fallback_llm_warning
    assert reason in data.fallback_llm_warning
    assert data.prompts["classify"].llm_data.config.model == "gpt-4o"
    assert "not-a-ciphertext" not in data.model_dump_json()


@pytest.mark.django_db
def test_a_binned_fallback_is_skipped_with_a_warning_that_names_it(node, fallback_config):
    fallback_config.delete()

    data = convert(node)

    assert data.fallback_llm is None
    assert data.fallback_llm_warning == (
        'Fallback LLM config "Backup" is in the recycle bin and was skipped.'
    )
    assert data.prompts["classify"].llm_data.config.model == "gpt-4o"


@pytest.mark.django_db
def test_a_binned_node_default_no_prompt_needs_does_not_stop_the_run(node, primary_config, fallback_config):
    ClassificationDecisionTablePrompt.objects.filter(cdt_node=node).update(llm_config=fallback_config)
    primary_id = primary_config.pk
    primary_config.delete()
    node.refresh_from_db()
    # The node still links the binned default: the run goes on although it cannot be used.
    assert node.default_llm_config_id == primary_id

    data = convert(node)

    assert data.prompts["classify"].llm_data.config.model == "gpt-3.5-turbo"


@pytest.mark.django_db
def test_fallback_secret_is_resolved_in_the_graphs_organization(
    node, fallback_config, beta  # noqa: F811
):
    foreign_secret = secret_service.create(text="sk-beta", org=beta, name="beta-key")
    LLMConfig.objects.filter(pk=fallback_config.pk).update(api_key_secret=foreign_secret)

    data = convert(node, org_id=node.graph.org_id)

    assert data.fallback_llm is None
    assert "SecretResolutionError" in data.fallback_llm_warning
