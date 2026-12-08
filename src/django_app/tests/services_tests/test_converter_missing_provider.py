"""A config whose provider was deleted fails conversion with an error naming the config."""

import pytest

from ai_models.services.org_default_model_resolver import OrgDefaultModelResolver
from rbac.models import Organization
from tables.exceptions import ConfigProviderMissingError
from ai_models.models import EmbeddingConfig, EmbeddingModel, LLMConfig, LLMModel, Provider
from tables.services.converter_service import ConverterService


@pytest.fixture
def org(db):
    return Organization.objects.create(name="MissingProvider Org")


@pytest.fixture
def provider(db):
    provider, _ = Provider.objects.get_or_create(name="openai")
    return provider


def _embedding_config(org, provider, name):
    model = EmbeddingModel.objects.create(name="emb", org=org, embedding_provider=provider)
    EmbeddingConfig.objects.create(custom_name=name, model=model, org=org)
    return lambda: ConverterService().convert_embedding_config_to_pydantic(
        EmbeddingConfig.objects.select_related("model__embedding_provider").get(custom_name=name)
    )


def _llm_config(org, provider, name):
    model = LLMModel.objects.create(name="llm", org=org, llm_provider=provider)
    LLMConfig.objects.create(custom_name=name, model=model, org=org)
    return lambda: ConverterService().convert_llm_config_to_pydantic(
        LLMConfig.objects.select_related("model__llm_provider").get(custom_name=name)
    )


CONFIG_KINDS = {"embedding": (_embedding_config, "emb"), "llm": (_llm_config, "llm")}


@pytest.mark.django_db
@pytest.mark.parametrize("kind", list(CONFIG_KINDS))
def test_provider_deleted_refuses_conversion_naming_the_config(org, provider, kind):
    build, _ = CONFIG_KINDS[kind]
    convert = build(org, provider, "Docs config")
    provider.delete()

    with pytest.raises(ConfigProviderMissingError) as error_info:
        convert()

    assert error_info.value.status_code == 400
    assert "Docs config" in str(error_info.value.detail)


@pytest.mark.django_db
@pytest.mark.parametrize("kind", list(CONFIG_KINDS))
def test_provider_present_converts(org, provider, kind):
    build, model_name = CONFIG_KINDS[kind]

    data = build(org, provider, "ok")()

    assert (data.provider, data.config.model) == ("openai", model_name)


@pytest.mark.django_db
def test_embedding_config_without_model_refuses_conversion(org):
    config = EmbeddingConfig.objects.create(custom_name="Orphan embedder", model=None, org=org)

    with pytest.raises(ConfigProviderMissingError) as error_info:
        ConverterService().convert_embedding_config_to_pydantic(config)

    assert "Orphan embedder" in str(error_info.value.detail)


@pytest.mark.django_db
def test_llm_config_without_model_converts_to_none(org):
    config = LLMConfig.objects.create(custom_name="no model", model=None, org=org)

    assert ConverterService().convert_llm_config_to_pydantic(config) is None


@pytest.fixture
def cdt_node(org):
    from tables.models import ClassificationDecisionTableNode, Graph

    graph = Graph.objects.create(name="cdt-missing-provider", org=org)
    return ClassificationDecisionTableNode.objects.create(graph=graph)


@pytest.mark.django_db
class TestClassificationDecisionTableMissingProvider:
    def _convert(self, node):
        from utils.graph_utils import NodeNameResolver

        node = type(node).objects.get(pk=node.pk)
        return ConverterService().convert_classification_decision_table_node_to_pydantic(
            node,
            resolver=NodeNameResolver(graph_id=node.graph_id),
            graph_id=node.graph_id,
            default_model_resolver=OrgDefaultModelResolver(None, roles=()),
        )

    def _config(self, org, name, provider):
        model = LLMModel.objects.create(name=f"model-{name}", org=org, llm_provider=provider)
        return LLMConfig.objects.create(custom_name=name, model=model, org=org)

    def test_prompt_falling_back_to_default_config_with_deleted_provider_raises(
        self, org, cdt_node
    ):
        from tables.models import ClassificationDecisionTablePrompt

        doomed_provider = Provider.objects.create(name="doomed-provider")
        cdt_node.default_llm_config = self._config(org, "Default LLM", doomed_provider)
        cdt_node.save()
        ClassificationDecisionTablePrompt.objects.create(cdt_node=cdt_node, prompt_key="p1")
        doomed_provider.delete()

        with pytest.raises(ConfigProviderMissingError) as error_info:
            self._convert(cdt_node)

        assert "Default LLM" in str(error_info.value.detail)

    def test_prompt_with_own_valid_config_ignores_default_with_deleted_provider(
        self, org, provider, cdt_node
    ):
        from tables.models import ClassificationDecisionTablePrompt

        doomed_provider = Provider.objects.create(name="doomed-provider")
        cdt_node.default_llm_config = self._config(org, "Default LLM", doomed_provider)
        cdt_node.save()
        ClassificationDecisionTablePrompt.objects.create(
            cdt_node=cdt_node,
            prompt_key="p1",
            llm_config=self._config(org, "Own LLM", provider),
        )
        doomed_provider.delete()

        data = self._convert(cdt_node)

        assert data.prompts["p1"].llm_data.provider == "openai"
