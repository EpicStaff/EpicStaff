from copy import deepcopy

import pytest

from tables.models import (
    Graph,
    McpTool,
    PythonCodeTool,
)
from ai_models.models import EmbeddingConfig, EmbeddingModel, LLMConfig, LLMModel, Provider
from agents.models import AgentDefinition, Surface
from tables.models.label_models import Label
from rbac.models import Organization
from realtime.models import OpenAIRealtimeConfig
from tables.import_export.enums import EntityType
from tables.import_export.registry import entity_registry
from tables.import_export.services.import_service import ImportService
from tables.import_export.schemas import ImportSettings
from tests.helpers import UNRESTRICTED_EXPORT_POLICY


@pytest.fixture
def org_b(db):
    return Organization.objects.create(name="Org B import target")


def _import(export_data, org_id):
    return ImportService(entity_registry).import_data(
        export_data,
        export_data["main_entity"],
        settings=ImportSettings(),
        org_id=org_id,
    )


@pytest.mark.django_db
class TestStrictCrossOrg:
    def test_agent_definition_not_reused_across_orgs(
        self, exportable_agent_definition, export_service, org_b
    ):
        export_data = export_service.export_entities(
            EntityType.AGENT_DEFINITION,
            [exportable_agent_definition.id],
            policy=UNRESTRICTED_EXPORT_POLICY,
        ).data

        id_mapper, _ = _import(export_data, org_b.id)

        # The definition and its LLMConfig must be CREATED in org_b, not reused
        # from default_org.
        assert id_mapper.get_reused_ids(EntityType.AGENT_DEFINITION) == []
        new_definition = AgentDefinition.objects.get(
            id=id_mapper.get_created_ids(EntityType.AGENT_DEFINITION)[0]
        )
        assert new_definition.org_id == org_b.id

        new_cfg_ids = id_mapper.get_created_ids(EntityType.LLM_CONFIG)
        assert new_cfg_ids, "LLM config should be created in org_b, not reused"
        assert LLMConfig.objects.get(id=new_cfg_ids[0]).org_id == org_b.id

    def test_config_reused_within_same_org(
        self, exportable_agent_definition, export_service, default_org
    ):
        export_data = export_service.export_entities(
            EntityType.AGENT_DEFINITION,
            [exportable_agent_definition.id],
            policy=UNRESTRICTED_EXPORT_POLICY,
        ).data

        id_mapper, _ = _import(export_data, default_org.id)

        # Same org: the existing LLMConfig is reused, not duplicated
        assert id_mapper.get_reused_ids(
            EntityType.LLM_CONFIG
        ), "should reuse in same org"


@pytest.mark.django_db
class TestMcpAndLabelCrossOrg:
    def test_mcp_created_in_active_org(self, default_org, org_b):
        mcp = McpTool.objects.create(
            name="shared-mcp", transport="http://x", tool_name="t", org=default_org
        )
        strategy = entity_registry.get_strategy(EntityType.MCP_TOOL)
        export_data = {
            "main_entity": EntityType.MCP_TOOL,
            EntityType.MCP_TOOL: [strategy.export_entity(mcp)],
        }

        id_mapper, _ = _import(export_data, org_b.id)

        created = id_mapper.get_created_ids(EntityType.MCP_TOOL)
        assert created, "mcp tool must be created in org_b"
        assert McpTool.objects.get(id=created[0]).org_id == org_b.id

    def test_label_created_in_active_org(self, default_org, org_b):
        label = Label.objects.create(name="Shared Label", org=default_org)
        export_data = {
            "main_entity": EntityType.GRAPH,
            EntityType.LABEL: [
                {"id": label.id, "name": label.name, "parent": None, "metadata": {}}
            ],
            EntityType.GRAPH: [],
        }
        id_mapper, _ = ImportService(entity_registry).import_data(
            export_data,
            EntityType.GRAPH,
            settings=ImportSettings(import_labels=True),
            org_id=org_b.id,
        )
        created = id_mapper.get_created_ids(EntityType.LABEL)
        assert created, "label must be created in org_b"
        assert Label.objects.get(id=created[0]).org_id == org_b.id

    def test_tool_scope_label_not_attached_to_imported_graph(
        self, export_service, default_org
    ):
        graph = Graph.objects.create(name="label-scope-graph", org=default_org)
        flow_label = Label.objects.create(
            name="flow-label", org=default_org, scope=Label.Scope.FLOW
        )
        tool_label = Label.objects.create(
            name="tool-label", org=default_org, scope=Label.Scope.TOOL
        )
        graph.labels.add(flow_label, tool_label)

        export_data = export_service.export_entities(
            EntityType.GRAPH, [graph.id], policy=UNRESTRICTED_EXPORT_POLICY
        ).data

        id_mapper, _ = ImportService(entity_registry).import_data(
            export_data,
            EntityType.GRAPH,
            settings=ImportSettings(import_labels=True),
            org_id=default_org.id,
        )

        new_graph = Graph.objects.get(id=id_mapper.get_created_ids(EntityType.GRAPH)[0])
        new_graph_label_names = set(new_graph.labels.values_list("name", flat=True))
        assert "flow-label" in new_graph_label_names
        assert "tool-label" not in new_graph_label_names


@pytest.mark.django_db
class TestAgentGroupNeverTravels:
    """A group is an org-local agent-scope label: exports never carry it, imports
    never create one."""

    @pytest.fixture
    def group(self, default_org):
        return Label.objects.create(name="Sales", org=default_org, scope=Label.Scope.AGENT)

    def test_exported_agent_carries_no_group_and_imports_ungrouped(
        self, export_service, default_org, org_b, group
    ):
        agent = AgentDefinition.objects.create(name="grouped-agent", org=default_org, group=group)
        export_data = export_service.export_entities(
            EntityType.AGENT_DEFINITION, [agent.id], policy=UNRESTRICTED_EXPORT_POLICY
        ).data

        id_mapper, _ = _import(export_data, org_b.id)

        assert "group" not in export_data[EntityType.AGENT_DEFINITION][0]
        imported = AgentDefinition.objects.get(
            id=id_mapper.get_created_ids(EntityType.AGENT_DEFINITION)[0]
        )
        assert imported.group_id is None

    def test_exported_shared_surface_carries_no_group_and_imports_ungrouped(
        self, export_service, default_org, org_b, group
    ):
        surface = Surface.objects.create(name="grouped-surface", org=default_org, group=group)
        export_data = export_service.export_entities(
            EntityType.SURFACE, [surface.id], policy=UNRESTRICTED_EXPORT_POLICY
        ).data

        id_mapper, _ = _import(export_data, org_b.id)

        assert "group" not in export_data[EntityType.SURFACE][0]
        imported = Surface.objects.get(id=id_mapper.get_created_ids(EntityType.SURFACE)[0])
        assert imported.group_id is None

    def test_agent_scope_label_in_a_file_is_imported_as_flow_label(self, org_b):
        export_data = {
            "main_entity": EntityType.GRAPH,
            EntityType.LABEL: [
                {"id": 901, "name": "outer", "parent": None, "metadata": {}, "scope": "agent"},
                {"id": 902, "name": "inner", "parent": 901, "metadata": {}, "scope": "agent"},
            ],
            EntityType.GRAPH: [],
        }

        id_mapper, _ = ImportService(entity_registry).import_data(
            export_data,
            EntityType.GRAPH,
            settings=ImportSettings(import_labels=True),
            org_id=org_b.id,
        )

        created = Label.objects.filter(id__in=id_mapper.get_created_ids(EntityType.LABEL))
        assert {label.name for label in created} == {"outer", "inner"}
        assert {label.scope for label in created} == {Label.Scope.FLOW}
        assert not Label.objects.filter(org=org_b, scope=Label.Scope.AGENT).exists()


@pytest.mark.django_db
class TestHybridCrossOrg:
    def test_builtin_model_reused_custom_tool_created(
        self, exportable_agent_definition, export_service, org_b
    ):
        export_data = export_service.export_entities(
            EntityType.AGENT_DEFINITION,
            [exportable_agent_definition.id],
            policy=UNRESTRICTED_EXPORT_POLICY,
        ).data

        id_mapper, _ = _import(export_data, org_b.id)

        # Built-in model (is_custom=False) is shared across orgs -> reused
        assert id_mapper.get_reused_ids(
            EntityType.LLM_MODEL
        ), "built-in model should be reused across orgs"

        # Custom python tool is org-owned -> created in org_b, not reused
        created_tools = id_mapper.get_created_ids(EntityType.PYTHON_CODE_TOOL)
        assert created_tools, "custom tool must be created in org_b"
        new_tool = PythonCodeTool.objects.get(id=created_tools[0])
        assert new_tool.org_id == org_b.id
        assert new_tool.built_in is False


@pytest.mark.django_db
class TestProviderRealtimeConfigCrossOrg:
    """Provider realtime configs are created in the importing org, never reused
    across orgs."""

    def test_created_in_active_org_not_reused_cross_org(self, default_org, org_b):
        OpenAIRealtimeConfig.objects.create(
            org=default_org, custom_name="shared-cfg", model_name="gpt-realtime-1.5"
        )
        existing = OpenAIRealtimeConfig.objects.get(custom_name="shared-cfg")
        strategy = entity_registry.get_strategy(EntityType.OPENAI_REALTIME_CONFIG)
        export_data = {
            "main_entity": EntityType.OPENAI_REALTIME_CONFIG,
            EntityType.OPENAI_REALTIME_CONFIG: [strategy.export_entity(existing)],
        }

        id_mapper, _ = _import(export_data, org_b.id)

        created = id_mapper.get_created_ids(EntityType.OPENAI_REALTIME_CONFIG)
        assert created, "config must be created in org_b, not reused from default_org"
        assert OpenAIRealtimeConfig.objects.get(id=created[0]).org_id == org_b.id

    def test_unique_name_check_is_org_scoped(self, default_org):
        OpenAIRealtimeConfig.objects.create(
            org=default_org, custom_name="dup-cfg", model_name="gpt-realtime-1.5"
        )
        strategy = entity_registry.get_strategy(EntityType.OPENAI_REALTIME_CONFIG)
        data = {"custom_name": "dup-cfg", "model_name": "gpt-realtime-1.5"}

        created = strategy.create_entity(data, None, org_id=default_org.id)

        # Same-org duplicate name must be disambiguated, not collide.
        assert created.custom_name != "dup-cfg"


@pytest.mark.django_db
class TestGraphCrossOrg:
    def test_graph_imported_into_active_org_keeps_name(
        self, rich_seeded_db, export_service, org_b
    ):
        graph = rich_seeded_db["graph"]  # "graph1" in default_org
        export_data = export_service.export_entities(
            EntityType.GRAPH, [graph.id], policy=UNRESTRICTED_EXPORT_POLICY
        ).data

        id_mapper, _ = _import(export_data, org_b.id)

        new_graph = Graph.objects.get(id=id_mapper.get_created_ids(EntityType.GRAPH)[0])
        assert new_graph.org_id == org_b.id
        # name not suffixed: "graph1" doesn't exist in org_b (naming is org-scoped)
        assert new_graph.name == "graph1"


MODEL_NAME = "house-model"
MODEL_KINDS = {
    EntityType.LLM_CONFIG: (EntityType.LLM_MODEL, LLMModel, LLMConfig, "llm_provider"),
    EntityType.EMBEDDING_CONFIG: (
        EntityType.EMBEDDING_MODEL,
        EmbeddingModel,
        EmbeddingConfig,
        "embedding_provider",
    ),
}


@pytest.mark.django_db
@pytest.mark.parametrize("config_type", MODEL_KINDS, ids=["llm", "embedding"])
class TestCustomModelCrossOrg:
    """A model's name is what the provider is called with, so an import never changes it."""

    def _model(self, config_type, org, provider_name="openai", **fields):
        _, model_class, _, provider_field = MODEL_KINDS[config_type]
        provider = Provider.objects.get_or_create(name=provider_name)[0]
        return model_class.objects.create(
            name=MODEL_NAME, is_custom=True, org=org, **{provider_field: provider}, **fields
        )

    def _file_with_a_config(self, config_type, export_service, model) -> dict:
        """The export of a config on `model`, which the import takes as a dependency."""
        config_class = MODEL_KINDS[config_type][2]
        config = config_class.objects.create(custom_name="house", model=model, org=model.org)
        export_data = export_service.export_entities(
            config_type, [config.id], policy=UNRESTRICTED_EXPORT_POLICY
        ).data
        return {**export_data, "main_entity": EntityType.GRAPH, EntityType.GRAPH: []}

    def test_a_second_import_reuses_the_copies_the_first_one_made(
        self, config_type, export_service, default_org, org_b
    ):
        _, model_class, config_class, _ = MODEL_KINDS[config_type]
        source = self._model(config_type, default_org)
        file = self._file_with_a_config(config_type, export_service, source)

        _import(deepcopy(file), org_b.id)
        # The source organization's model is never used: org_b gets a copy of its own.
        first_model = model_class.objects.get(org=org_b)
        first_config = config_class.objects.get(org=org_b)
        assert (first_model.name, first_config.model_id) == (MODEL_NAME, first_model.id)

        _import(deepcopy(file), org_b.id)

        assert list(model_class.objects.filter(org=org_b)) == [first_model]
        assert list(config_class.objects.filter(org=org_b)) == [first_config]

    def test_the_org_s_model_is_reused_unchanged_when_only_its_other_fields_differ(
        self, config_type, export_service, default_org, org_b
    ):
        model_type, model_class, _, _ = MODEL_KINDS[config_type]
        own_fields = {"is_visible": False}
        if model_class is LLMModel:
            own_fields["description"] = "ours"
        existing = self._model(config_type, org_b, **own_fields)
        source = self._model(config_type, default_org)
        file = self._file_with_a_config(config_type, export_service, source)

        id_mapper, _ = _import(file, org_b.id)

        assert id_mapper.get(model_type, source.id) == existing.id
        [stored] = model_class.objects.filter(org=org_b).values("name", *own_fields)
        assert stored == {"name": MODEL_NAME, **own_fields}

    def test_a_same_named_model_of_another_provider_does_not_rename_the_imported_one(
        self, config_type, export_service, default_org, org_b
    ):
        _, model_class, _, provider_field = MODEL_KINDS[config_type]
        self._model(config_type, org_b, provider_name="azure")
        source = self._model(config_type, default_org)
        file = self._file_with_a_config(config_type, export_service, source)

        _import(file, org_b.id)

        stored = model_class.objects.filter(org=org_b).values_list("name", f"{provider_field}__name")
        assert sorted(stored) == [(MODEL_NAME, "azure"), (MODEL_NAME, "openai")]
