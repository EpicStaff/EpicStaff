import pytest
from copy import deepcopy
from datetime import datetime, timezone as dt_timezone

from django.utils import timezone

from rest_framework.exceptions import ValidationError

from rbac.models import Organization
from rbac.models.enums import Permission, ResourceType
from tables.models import (
    Agent,
    AgentNode,
    AgentTag,
    Graph,
    GraphTag,
    McpTool,
    RealtimeModel,
    RealtimeTranscriptionModel,
    WebhookTrigger,
)
from ai_models.models import (
    EmbeddingConfig,
    EmbeddingModel,
    EmbeddingModelTag,
    LLMConfig,
    LLMConfigTag,
    LLMModel,
    LLMModelTag,
    Provider,
)
from agents.models import (
    AgentDefinition,
    Surface,
    SurfaceMcpTool,
    SurfacePythonTool,
    ToolMode,
)
from tables.constants.organization_constants import DEFAULT_ORGANIZATION_NAME
from tables.import_export.registry import entity_registry
from tables.import_export.enums import EntityType
from tables.import_export.id_mapper import IDMapper
from tables.import_export.services.import_service import ImportService
from tables.import_export.services.partial_export_service import (
    GraphPartialExportService,
    NodeRef,
)
from tables.import_export.services.partial_import_service import PartialImportService
from tables.import_export.strategies.llm_models import LLMModelStrategy
from tables.import_export.utils import nest_owned_surface_entries
from tests.helpers import UNRESTRICTED_EXPORT_POLICY
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


@pytest.fixture
def default_org(db):
    return Organization.objects.get_or_create(name=DEFAULT_ORGANIZATION_NAME)[0]


def _get_strategy(entity_type):
    return entity_registry.get_strategy(entity_type)


def _build_identity_mapper(export_data):
    """Build an IDMapper where every old ID maps to itself (for tests against existing DB)."""
    mapper = IDMapper()
    for entity_type, entities in export_data.items():
        if entity_type == "main_entity":
            continue
        if isinstance(entities, list):
            for entity in entities:
                if isinstance(entity, dict) and "id" in entity:
                    mapper.map(
                        entity_type, entity["id"], entity["id"], was_created=False
                    )
    return mapper


def _export(export_service, entity_type, instance) -> dict:
    return export_service.export_entities(
        entity_type, [instance.id], policy=UNRESTRICTED_EXPORT_POLICY
    ).data


# ──────────────────────────────────────────
# AgentDefinition Strategy
# ──────────────────────────────────────────


@pytest.fixture
def mcp_tool(default_org):
    return McpTool.objects.create(
        org=default_org,
        name="mcp_tool_1",
        transport="https://example.com/mcp",
        tool_name="search",
    )


@pytest.fixture
def agent_definition(rich_seeded_db, default_org):
    return AgentDefinition.objects.create(
        org=default_org,
        name="agent_def_1",
        description="description",
        instruction_list=[{"name": "Instruction_1.md", "content": "instructions"}],
        metadata={"key": "value"},
        llm_config=rich_seeded_db["llm_config"],
        max_iter=5,
    )


@pytest.fixture
def fallback_llm_config(agent_definition, default_org):
    return LLMConfig.objects.create(
        custom_name="fallback config",
        model=agent_definition.llm_config.model,
        parameters={"temperature": 0.9},
        org=default_org,
    )


def _set_field(field, value):
    def edit(data, agent_definition):
        data[field] = value

    return edit


@pytest.mark.django_db
class TestAgentDefinitionStrategy:
    @pytest.mark.parametrize(
        "edit_file, reused",
        [
            (lambda data, agent_definition: None, True),
            (_set_field("name", "different_name"), False),
            (
                _set_field(
                    "instruction_list",
                    [{"name": "Instruction_1.md", "content": "different"}],
                ),
                False,
            ),
            (_set_field("llm_config", None), False),
        ],
        ids=["unchanged", "name", "instruction-list", "llm-config"],
    )
    def test_reimport_reuses_only_an_identical_agent(
        self, agent_definition, export_service, edit_file, reused
    ):
        export_data = _export(export_service, EntityType.AGENT_DEFINITION, agent_definition)
        data = deepcopy(export_data[EntityType.AGENT_DEFINITION][0])
        edit_file(data, agent_definition)

        found = _get_strategy(EntityType.AGENT_DEFINITION).find_existing(
            data, _build_identity_mapper(export_data)
        )

        assert found == (agent_definition if reused else None)

    @pytest.mark.parametrize(
        "file_has_fallback, stored_has_fallback, reused",
        [(True, True, True), (True, False, False), (False, True, False)],
        ids=["same-fallback", "only-file-has-fallback", "only-stored-has-fallback"],
    )
    def test_reimport_requires_the_same_fallback_config(
        self,
        agent_definition,
        fallback_llm_config,
        export_service,
        file_has_fallback,
        stored_has_fallback,
        reused,
    ):
        agent_definition.fallback_llm_config = (
            fallback_llm_config if file_has_fallback else None
        )
        agent_definition.save()
        export_data = _export(export_service, EntityType.AGENT_DEFINITION, agent_definition)
        agent_definition.fallback_llm_config = (
            fallback_llm_config if stored_has_fallback else None
        )
        agent_definition.save()
        data = deepcopy(export_data[EntityType.AGENT_DEFINITION][0])

        found = _get_strategy(EntityType.AGENT_DEFINITION).find_existing(
            data, _build_identity_mapper(export_data)
        )

        assert found == (agent_definition if reused else None)

    @pytest.mark.parametrize(
        "config_mapping, expected_primary, expected_fallback",
        [
            (
                {"primary": "new_primary", "fallback": "new_fallback"},
                "new_primary",
                "new_fallback",
            ),
            ({"primary": "primary", "fallback": "primary"}, "primary", None),
            ({"fallback": "fallback"}, None, None),
        ],
        ids=["remapped", "fallback-resolves-to-primary", "primary-unresolved"],
    )
    def test_create_entity_links_the_fallback_only_beside_a_distinct_primary(
        self,
        agent_definition,
        fallback_llm_config,
        export_service,
        default_org,
        config_mapping,
        expected_primary,
        expected_fallback,
    ):
        agent_definition.fallback_llm_config = fallback_llm_config
        agent_definition.save()
        export_data = _export(export_service, EntityType.AGENT_DEFINITION, agent_definition)
        model = agent_definition.llm_config.model
        configs = {
            "primary": agent_definition.llm_config,
            "fallback": fallback_llm_config,
            "new_primary": LLMConfig.objects.create(
                custom_name="new primary", model=model, org=default_org
            ),
            "new_fallback": LLMConfig.objects.create(
                custom_name="new fallback", model=model, org=default_org
            ),
        }
        mapper = IDMapper()
        for source, target in config_mapping.items():
            mapper.map(
                EntityType.LLM_CONFIG,
                configs[source].id,
                configs[target].id,
                was_created=target.startswith("new_"),
            )
        data = deepcopy(export_data[EntityType.AGENT_DEFINITION][0])

        created = _get_strategy(EntityType.AGENT_DEFINITION).create_entity(
            data, mapper, org_id=default_org.id
        )

        created.refresh_from_db()
        assert created.llm_config_id == (
            configs[expected_primary].id if expected_primary else None
        )
        assert created.fallback_llm_config_id == (
            configs[expected_fallback].id if expected_fallback else None
        )

    def test_import_into_another_org_creates_both_configs_and_links_the_fallback(
        self, agent_definition, fallback_llm_config, export_service, beta
    ):
        agent_definition.fallback_llm_config = fallback_llm_config
        agent_definition.save()
        export_data = _export(export_service, EntityType.AGENT_DEFINITION, agent_definition)

        id_mapper, _ = ImportService(entity_registry).import_data(
            export_data, EntityType.AGENT_DEFINITION, org_id=beta.id
        )

        imported = AgentDefinition.objects.get(
            id=id_mapper.get(EntityType.AGENT_DEFINITION, agent_definition.id)
        )
        assert imported.instruction_list == [
            {"name": "Instruction_1.md", "content": "instructions"}
        ]
        assert imported.llm_config_id == id_mapper.get(
            EntityType.LLM_CONFIG, agent_definition.llm_config_id
        )
        assert imported.fallback_llm_config_id == id_mapper.get(
            EntityType.LLM_CONFIG, fallback_llm_config.id
        )
        assert imported.fallback_llm_config_id != imported.llm_config_id
        assert imported.fallback_llm_config.org_id == beta.id

    def test_partial_import_keeps_the_fallback_of_a_copied_agent_node(
        self, agent_definition, fallback_llm_config, beta
    ):
        agent_definition.fallback_llm_config = fallback_llm_config
        agent_definition.save()
        source_graph = Graph.objects.create(org=agent_definition.org, name="source")
        agent_node = AgentNode.objects.create(
            graph=source_graph, agent_definition=agent_definition
        )
        export_result = GraphPartialExportService(entity_registry).export(
            [NodeRef(entity_type=EntityType.AGENT_NODE, node_id=agent_node.id)],
            org_id=agent_definition.org_id,
            policy=UNRESTRICTED_EXPORT_POLICY,
        )
        assert not export_result.has_errors, export_result.errors
        target_graph = Graph.objects.create(org=beta, name="target")

        result = PartialImportService(entity_registry).import_data(
            export_result.data, target_graph, org_id=beta.id
        )

        imported = AgentDefinition.objects.get(
            id=result.id_mapper.get(EntityType.AGENT_DEFINITION, agent_definition.id)
        )
        assert imported.org_id == beta.id
        assert imported.fallback_llm_config_id == result.id_mapper.get(
            EntityType.LLM_CONFIG, fallback_llm_config.id
        )
        assert imported.fallback_llm_config_id != imported.llm_config_id

    def test_reimport_of_a_legacy_instructions_file_reuses_the_agent(
        self, agent_definition, export_service
    ):
        export_data = _export(export_service, EntityType.AGENT_DEFINITION, agent_definition)
        data = deepcopy(export_data[EntityType.AGENT_DEFINITION][0])
        del data["instruction_list"]
        data["instructions"] = "instructions"
        data["metadata"] = {**data["metadata"], "instructions_format": "markdown"}

        found = _get_strategy(EntityType.AGENT_DEFINITION).find_existing(
            data, _build_identity_mapper(export_data)
        )

        assert found == agent_definition

    @pytest.mark.parametrize(
        "legacy_instructions,expected_instruction_list",
        [
            ("be brief", [{"name": "Instruction_1.md", "content": "be brief"}]),
            ("   ", []),
        ],
        ids=["text", "blank"],
    )
    def test_create_entity_converts_legacy_instructions(
        self,
        agent_definition,
        export_service,
        default_org,
        legacy_instructions,
        expected_instruction_list,
    ):
        export_data = _export(export_service, EntityType.AGENT_DEFINITION, agent_definition)
        data = deepcopy(export_data[EntityType.AGENT_DEFINITION][0])
        del data["instruction_list"]
        data["instructions"] = legacy_instructions
        data["metadata"] = {"key": "value", "instructions_format": "markdown"}

        created = _get_strategy(EntityType.AGENT_DEFINITION).create_entity(
            data, _build_identity_mapper(export_data), org_id=default_org.id
        )

        created.refresh_from_db()
        assert created.instruction_list == expected_instruction_list
        assert created.metadata == {"key": "value"}

    def test_create_entity_rejects_duplicate_instruction_names(
        self, agent_definition, export_service, default_org
    ):
        export_data = _export(export_service, EntityType.AGENT_DEFINITION, agent_definition)
        data = deepcopy(export_data[EntityType.AGENT_DEFINITION][0])
        data["instruction_list"] = [
            {"name": "Rules.md", "content": "a"},
            {"name": "rules.md", "content": "b"},
        ]
        count_before = AgentDefinition.objects.count()

        with pytest.raises(ValidationError):
            _get_strategy(EntityType.AGENT_DEFINITION).create_entity(
                data, _build_identity_mapper(export_data), org_id=default_org.id
            )

        assert AgentDefinition.objects.count() == count_before

    def test_find_existing_prefers_exact_name_over_newer_identical_copy(
        self, agent_definition, export_service, default_org
    ):
        AgentDefinition.objects.create(
            org=default_org,
            name="agent_def_1 #2",
            description=agent_definition.description,
            instruction_list=agent_definition.instruction_list,
            metadata=agent_definition.metadata,
            llm_config=agent_definition.llm_config,
            max_iter=agent_definition.max_iter,
        )
        export_data = _export(export_service, EntityType.AGENT_DEFINITION, agent_definition)
        data = nest_owned_surface_entries(export_data)[EntityType.AGENT_DEFINITION][0]

        found = _get_strategy(EntityType.AGENT_DEFINITION).find_existing(
            data, _build_identity_mapper(export_data)
        )

        assert found == agent_definition

    def test_find_existing_skips_copy_without_equivalent_owned_surface(
        self, agent_definition, export_service, default_org
    ):
        Surface.objects.create(
            org=default_org, name="owned_surface_x", owner_agent=agent_definition
        )
        export_data = _export(export_service, EntityType.AGENT_DEFINITION, agent_definition)
        # After export the original is renamed and a copy takes the exact name,
        # so the copy sorts first. It owns as many surfaces as the file, in the
        # same name family but with other content, so only the content pairing
        # can reject it.
        agent_definition.name = "agent_def_1 #2"
        agent_definition.save(update_fields=["name"])
        copy_without_equivalent = AgentDefinition.objects.create(
            org=default_org,
            name="agent_def_1",
            description=agent_definition.description,
            instruction_list=agent_definition.instruction_list,
            metadata=agent_definition.metadata,
            llm_config=agent_definition.llm_config,
            max_iter=agent_definition.max_iter,
        )
        Surface.objects.create(
            org=default_org,
            name="owned_surface_x #2",
            instructions="different",
            owner_agent=copy_without_equivalent,
        )
        data = nest_owned_surface_entries(export_data)[EntityType.AGENT_DEFINITION][0]

        found = _get_strategy(EntityType.AGENT_DEFINITION).find_existing(
            data, _build_identity_mapper(export_data)
        )

        assert found == agent_definition


LEGACY_NULL_EXECUTION_FIELDS = {
    "max_iter": None,
    "max_rpm": None,
    "max_execution_time": None,
    "cache": None,
    "max_retry_limit": None,
    "max_tool_calls": None,
    "tool_timeout": None,
    "max_consecutive_failures": None,
    "schema_max_retries": None,
}


LEGACY_SINGLETON_VALUES = {
    "max_iter": 25,
    "max_rpm": 10,
    "max_execution_time": 60,
    "max_retry_limit": 3,
    "max_tool_calls": 15,
    "tool_timeout": 300,
    "max_consecutive_failures": 3,
    "schema_max_retries": 2,
}


def _legacy_agent_definition_payload(export_service, agent_definition, **overrides):
    export_data = _export(export_service, EntityType.AGENT_DEFINITION, agent_definition)
    data = deepcopy(export_data[EntityType.AGENT_DEFINITION][0])
    data.update(overrides)
    return data, _build_identity_mapper(export_data)


@pytest.mark.django_db
class TestAgentDefinitionStrategyLegacyExecutionFields:
    def test_create_entity_replaces_nulls_with_legacy_singleton_values(
        self, agent_definition, export_service, default_org
    ):
        data, mapper = _legacy_agent_definition_payload(
            export_service, agent_definition, **LEGACY_NULL_EXECUTION_FIELDS
        )

        created = _get_strategy(EntityType.AGENT_DEFINITION).create_entity(
            data, mapper, org_id=default_org.id
        )

        created.refresh_from_db()
        for field_name, value in LEGACY_SINGLETON_VALUES.items():
            assert getattr(created, field_name) == value, field_name

    def test_create_entity_clamps_out_of_range_values(
        self, agent_definition, export_service, default_org
    ):
        data, mapper = _legacy_agent_definition_payload(
            export_service,
            agent_definition,
            max_iter=500,
            max_execution_time=5,
            max_retry_limit=-3,
            tool_timeout=99_999,
            default_temperature=3.5,
        )

        created = _get_strategy(EntityType.AGENT_DEFINITION).create_entity(
            data, mapper, org_id=default_org.id
        )

        created.refresh_from_db()
        assert created.max_iter == 90
        assert created.max_execution_time == 60
        assert created.max_retry_limit == 0
        assert created.tool_timeout == 1800
        assert created.default_temperature == 2.0

    @pytest.mark.parametrize("value", [float("nan"), float("inf")], ids=["nan", "inf"])
    def test_create_entity_turns_non_finite_temperature_into_null(
        self, agent_definition, export_service, default_org, value
    ):
        data, mapper = _legacy_agent_definition_payload(
            export_service, agent_definition, default_temperature=value
        )

        created = _get_strategy(EntityType.AGENT_DEFINITION).create_entity(
            data, mapper, org_id=default_org.id
        )

        created.refresh_from_db()
        assert created.default_temperature is None

    def test_find_existing_reuses_row_created_from_null_payload(
        self, agent_definition, export_service, default_org
    ):
        AgentDefinition.objects.filter(pk=agent_definition.pk).update(
            **LEGACY_SINGLETON_VALUES
        )
        data, mapper = _legacy_agent_definition_payload(
            export_service, agent_definition, **LEGACY_NULL_EXECUTION_FIELDS
        )

        found = _get_strategy(EntityType.AGENT_DEFINITION).find_existing(
            data, mapper, org_id=default_org.id
        )

        assert found == agent_definition


@pytest.fixture
def claude_agent_definition(agent_definition):
    """`agent_definition`, its primary config switched to a model that takes cache markers."""
    provider = Provider.objects.get_or_create(name="anthropic")[0]
    model = LLMModel.objects.get_or_create(name="claude-sonnet-5-5", llm_provider=provider)[0]
    LLMConfig.objects.filter(pk=agent_definition.llm_config_id).update(model=model)
    return AgentDefinition.objects.get(pk=agent_definition.pk)


@pytest.mark.django_db
class TestAgentDefinitionPromptCaching:
    def test_export_and_import_keep_prompt_caching_enabled(
        self, claude_agent_definition, export_service, import_service, beta
    ):
        agent_definition = claude_agent_definition
        AgentDefinition.objects.filter(pk=agent_definition.pk).update(
            prompt_caching_enabled=True
        )
        export_data = export_service.export_entities(
            EntityType.AGENT_DEFINITION,
            [agent_definition.id],
            policy=UNRESTRICTED_EXPORT_POLICY,
        ).data

        assert export_data[EntityType.AGENT_DEFINITION][0]["prompt_caching_enabled"] is True
        id_mapper, _ = import_service.import_data(
            export_data, export_data["main_entity"], org_id=beta.id
        )

        imported = AgentDefinition.objects.get(
            id=id_mapper.get_created_ids(EntityType.AGENT_DEFINITION)[0]
        )
        assert imported.org_id == beta.id
        assert imported.prompt_caching_enabled is True

    @pytest.mark.parametrize(
        ("source_fixture", "expected_reused"),
        [("claude_agent_definition", False), ("agent_definition", True)],
        # Without a Claude config the file's "on" is compared as the "off" it would be stored as.
        ids=["claude-config-stored-off", "no-claude-config"],
    )
    def test_find_existing_compares_prompt_caching_as_it_would_be_stored(
        self, request, export_service, default_org, source_fixture, expected_reused
    ):
        agent_definition = request.getfixturevalue(source_fixture)
        data, mapper = _legacy_agent_definition_payload(
            export_service, agent_definition, prompt_caching_enabled=True
        )

        found = _get_strategy(EntityType.AGENT_DEFINITION).find_existing(
            data, mapper, org_id=default_org.id
        )

        assert found == (agent_definition if expected_reused else None)

    @pytest.mark.parametrize(
        ("claude_fallback", "expected"),
        [(False, False), (True, True)],
        ids=["no-claude-config", "claude-fallback"],
    )
    def test_create_entity_keeps_it_on_only_with_a_claude_config(
        self, agent_definition, export_service, default_org, claude_fallback, expected
    ):
        if claude_fallback:
            provider = Provider.objects.get_or_create(name="anthropic")[0]
            claude_model = LLMModel.objects.get_or_create(
                name="claude-sonnet-5-5", llm_provider=provider
            )[0]
            AgentDefinition.objects.filter(pk=agent_definition.pk).update(
                fallback_llm_config=LLMConfig.objects.create(
                    custom_name="claude fallback", model=claude_model, org=default_org
                )
            )
        data, mapper = _legacy_agent_definition_payload(
            export_service, agent_definition, prompt_caching_enabled=True
        )

        created = _get_strategy(EntityType.AGENT_DEFINITION).create_entity(
            data, mapper, org_id=default_org.id
        )

        created.refresh_from_db()
        assert created.prompt_caching_enabled is expected


# ──────────────────────────────────────────
# Surface Strategy
# ──────────────────────────────────────────


@pytest.fixture
def surface_with_tools(rich_seeded_db, default_org, mcp_tool):
    surface = Surface.objects.create(
        org=default_org, name="surface_1", instructions="do things"
    )
    SurfacePythonTool.objects.create(
        surface=surface,
        python_tool=rich_seeded_db["python_code_tool"],
        mode=ToolMode.ALLOW,
    )
    SurfaceMcpTool.objects.create(
        surface=surface, mcp_tool=mcp_tool, mode=ToolMode.DENY
    )
    return surface


def _set_instructions(data):
    data["instructions"] = "different instructions"


def _flip_python_tool_mode(data):
    data["tools"][EntityType.PYTHON_CODE_TOOL][0]["mode"] = ToolMode.DENY


@pytest.mark.django_db
@pytest.mark.parametrize(
    "edit_file, reused",
    [(lambda data: None, True), (_set_instructions, False), (_flip_python_tool_mode, False)],
    ids=["unchanged", "instructions", "tool-mode"],
)
def test_surface_reimport_reuses_only_an_identical_surface(
    surface_with_tools, export_service, edit_file, reused
):
    export_data = _export(export_service, EntityType.SURFACE, surface_with_tools)
    data = deepcopy(export_data[EntityType.SURFACE][0])
    edit_file(data)

    found = _get_strategy(EntityType.SURFACE).find_existing(
        data, _build_identity_mapper(export_data)
    )

    assert found == (surface_with_tools if reused else None)


# ──────────────────────────────────────────
# AgentDefinition + Surface dedup on re-import
# ──────────────────────────────────────────


@pytest.fixture
def graph_with_agent_node(rich_seeded_db, default_org):
    agent_definition = AgentDefinition.objects.create(
        org=default_org,
        name="flow_agent_def",
        description="description",
        instruction_list=[{"name": "Instruction_1.md", "content": "instructions"}],
        llm_config=rich_seeded_db["llm_config"],
    )
    shared_surface = Surface.objects.create(
        org=default_org, name="flow_shared_surface"
    )

    graph = Graph.objects.create(
        org=default_org, name="flow_graph_1", metadata={"nodes": [], "edges": []}
    )
    agent_node = AgentNode.objects.create(
        graph=graph, agent_definition=agent_definition
    )
    agent_node.surface_list.set([shared_surface])

    return graph


@pytest.mark.django_db
def test_reimporting_same_graph_does_not_duplicate_agent_or_surface(
    graph_with_agent_node, export_service, import_service, default_org
):
    export_data = _export(export_service, EntityType.GRAPH, graph_with_agent_node)

    import_service.import_data(
        deepcopy(export_data), EntityType.GRAPH, org_id=default_org.id
    )
    agent_definition_count_after_first_import = AgentDefinition.objects.count()
    surface_count_after_first_import = Surface.objects.count()

    import_service.import_data(
        deepcopy(export_data), EntityType.GRAPH, org_id=default_org.id
    )

    assert AgentDefinition.objects.count() == agent_definition_count_after_first_import
    assert Surface.objects.count() == surface_count_after_first_import


# ──────────────────────────────────────────
# LLMConfig / EmbeddingConfig
# ──────────────────────────────────────────


@pytest.mark.django_db
def test_llm_config_parameters_and_connection_round_trip(
    exportable_agent_definition, export_service, default_org
):
    source_config = exportable_agent_definition.llm_config
    reasoning_model, _ = LLMModel.objects.get_or_create(
        name="gpt-5-mini", llm_provider=source_config.model.llm_provider, org=None
    )
    LLMConfig.objects.filter(pk=source_config.pk).update(
        model=reasoning_model,
        parameters={"reasoning_effort": "high"},
        connection={"base_url": "https://gateway.example/v1"},
    )
    export_data = _export(
        export_service, EntityType.AGENT_DEFINITION, exportable_agent_definition
    )
    config_data = deepcopy(export_data[EntityType.LLM_CONFIG][0])

    new_config = _get_strategy(EntityType.LLM_CONFIG).create_entity(
        config_data, _build_identity_mapper(export_data), org_id=default_org.id
    )

    new_config.refresh_from_db()
    assert new_config.pk != source_config.pk
    assert new_config.parameters == {"reasoning_effort": "high"}
    assert new_config.connection == {"base_url": "https://gateway.example/v1"}


SOURCE_CREATED_AT = datetime(2001, 1, 1, tzinfo=dt_timezone.utc)
HEADER_MARKERS = {"Authorization": "Bearer epicstaff_secret(GATEWAY_TOKEN)"}


def _exported_with_old_creation_time(export_service, entity_type, instance) -> dict:
    type(instance).objects.filter(pk=instance.pk).update(created_at=SOURCE_CREATED_AT)
    return _export(export_service, entity_type, instance)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "stored_headers, file_headers, reused",
    [
        (HEADER_MARKERS, HEADER_MARKERS, True),
        # None: an export that predates extra_headers describes a config without headers.
        ({}, None, True),
        ({}, HEADER_MARKERS, False),
    ],
    ids=["same-headers", "pre-extra-headers-file", "different-headers"],
)
def test_embedding_config_reimport_reuses_only_the_same_headers(
    embedding_config, export_service, default_org, stored_headers, file_headers, reused
):
    embedding_config.extra_headers = stored_headers
    embedding_config.save(update_fields=["extra_headers"])
    # The stored row is older than the import; creation time must not block reuse.
    export_data = _exported_with_old_creation_time(
        export_service, EntityType.EMBEDDING_CONFIG, embedding_config
    )
    config_data = deepcopy(export_data[EntityType.EMBEDDING_CONFIG][0])
    if file_headers is None:
        config_data.pop("extra_headers")
    else:
        config_data["extra_headers"] = file_headers

    found = _get_strategy(EntityType.EMBEDDING_CONFIG).find_existing(
        config_data, _build_identity_mapper(export_data), org_id=default_org.id
    )

    assert found == (embedding_config if reused else None)


LLM_CONFIGS_CRUD = Permission.CREATE | Permission.READ | Permission.UPDATE | Permission.DELETE


@pytest.fixture
def secrets_use_user(custom_role_user, default_org):
    return custom_role_user(
        default_org,
        "import-marker-use@example.com",
        {
            ResourceType.SECRETS: Permission.READ | Permission.USE,
            ResourceType.LLM_CONFIGS: LLM_CONFIGS_CRUD,
        },
    )


@pytest.fixture
def no_secrets_use_user(custom_role_user, default_org):
    return custom_role_user(
        default_org,
        "import-marker-nouse@example.com",
        {ResourceType.SECRETS: Permission.READ, ResourceType.LLM_CONFIGS: LLM_CONFIGS_CRUD},
    )


@pytest.fixture
def llm_config_to_export(gpt_4o_llm, default_org):
    return LLMConfig.objects.create(custom_name="ImportLLM", model=gpt_4o_llm, org=default_org)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "entity_type, config_fixture",
    [
        (EntityType.EMBEDDING_CONFIG, "embedding_config"),
        (EntityType.LLM_CONFIG, "llm_config_to_export"),
    ],
)
class TestConfigImportExtraHeaders:
    def _create(self, request, export_service, entity_type, config, headers, **kwargs):
        export_data = _export(export_service, entity_type, config)
        config_data = deepcopy(export_data[entity_type][0])
        config_data["extra_headers"] = headers
        return _get_strategy(entity_type).create_entity(
            config_data, _build_identity_mapper(export_data), **kwargs
        )

    @pytest.mark.parametrize(
        "user_fixture, headers, imported",
        [
            ("no_secrets_use_user", HEADER_MARKERS, False),
            (None, HEADER_MARKERS, False),
            ("secrets_use_user", HEADER_MARKERS, True),
            ("no_secrets_use_user", {"X-Trace": "t"}, True),
        ],
        ids=[
            "markers-without-secrets-use",
            "markers-without-a-user",
            "markers-with-secrets-use",
            "plain-headers-without-secrets-use",
        ],
    )
    def test_secret_markers_need_secrets_use(
        self,
        request,
        export_service,
        default_org,
        entity_type,
        config_fixture,
        user_fixture,
        headers,
        imported,
    ):
        config = request.getfixturevalue(config_fixture)
        model = type(config)
        user_kwargs = {"user": request.getfixturevalue(user_fixture)} if user_fixture else {}
        count_before = model.objects.count()

        if imported:
            new_config = self._create(
                request, export_service, entity_type, config, headers,
                org_id=default_org.id, **user_kwargs,
            )
            new_config.refresh_from_db()
            assert new_config.pk != config.pk
            assert new_config.extra_headers == headers
        else:
            with pytest.raises(ValidationError) as error:
                self._create(
                    request, export_service, entity_type, config, headers,
                    org_id=default_org.id, **user_kwargs,
                )
            assert "extra_headers" in error.value.detail
            assert model.objects.count() == count_before

    def test_malformed_headers_are_rejected(
        self, request, export_service, default_org, secrets_use_user, entity_type, config_fixture
    ):
        config = request.getfixturevalue(config_fixture)

        with pytest.raises(ValidationError) as error:
            self._create(
                request, export_service, entity_type, config, {"X-Key": 1},
                org_id=default_org.id, user=secrets_use_user,
            )

        assert "extra_headers" in error.value.detail


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("entity_type", "source"),
    [
        (EntityType.LLM_CONFIG, lambda request: request.getfixturevalue("rich_seeded_db")["llm_config"]),
        (EntityType.EMBEDDING_CONFIG, lambda request: request.getfixturevalue("embedding_config")),
        (EntityType.AGENT_DEFINITION, lambda request: request.getfixturevalue("agent_definition")),
    ],
    ids=["llm-config", "embedding-config", "agent-definition"],
)
def test_an_imported_row_gets_its_own_creation_time(
    request, export_service, default_org, entity_type, source
):
    """Whatever creation time a hand-edited file carries, the imported row is
    stamped when it is created."""
    instance = source(request)
    export_data = _exported_with_old_creation_time(export_service, entity_type, instance)
    entity_data = deepcopy(export_data[entity_type][0])
    entity_data["created_at"] = SOURCE_CREATED_AT.isoformat()
    before = timezone.now()

    created = _get_strategy(entity_type).create_entity(
        entity_data, _build_identity_mapper(export_data), org_id=default_org.id
    )

    created.refresh_from_db()
    assert created.pk != instance.pk
    assert created.created_at >= before


# ──────────────────────────────────────────
# WebhookTrigger / TelegramTriggerNode
# ──────────────────────────────────────────


@pytest.mark.django_db
def test_webhook_trigger_import_stamps_the_active_org(default_org):
    # org_id is NOT NULL; an import that left it out used to fail with a 500.
    new_trigger = _get_strategy(EntityType.WEBHOOK_TRIGGER).create_entity(
        {"path": "imported-webhook"}, IDMapper(), org_id=default_org.id
    )

    new_trigger.refresh_from_db()
    assert new_trigger.org_id == default_org.id
    assert new_trigger.path == "imported-webhook"


@pytest.mark.django_db
def test_telegram_trigger_node_import_remaps_its_webhook_trigger(rich_seeded_db, default_org):
    # The old id used to pass straight through and fail on any DB without it.
    graph = rich_seeded_db["graph"]
    old_trigger = WebhookTrigger.objects.create(path="old-webhook", org=default_org)
    new_trigger = WebhookTrigger.objects.create(path="new-webhook", org=default_org)
    mapper = IDMapper()
    mapper.map(EntityType.GRAPH, graph.id, graph.id, was_created=False)
    mapper.map(EntityType.WEBHOOK_TRIGGER, old_trigger.id, new_trigger.id)

    node = _get_strategy(EntityType.TELEGRAM_TRIGGER_NODE).create_entity(
        {
            "node_name": "telegram_node_1",
            "graph": graph.id,
            "webhook_trigger": old_trigger.id,
            "fields": [],
        },
        mapper,
    )

    assert node.webhook_trigger_id == new_trigger.id


# ──────────────────────────────────────────
# LLMModel: per-org names, org fallback, predefined guard
# ──────────────────────────────────────────


@pytest.fixture
def org_a_ie(db):
    return Organization.objects.create(name="IE Org A")


@pytest.fixture
def org_b_ie(db):
    return Organization.objects.create(name="IE Org B")


def _llm_model_payload(name, **extra):
    return {"name": name, "provider_name": "openai", "tags": [], "is_visible": True, **extra}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "target_org_fixture, keeps_name",
    [("org_b_ie", True), ("org_a_ie", False)],
    ids=["other-org-owns-the-name", "same-org-owns-the-name"],
)
def test_llm_model_import_renames_only_around_a_name_in_the_target_org(
    request, org_a_ie, target_org_fixture, keeps_name
):
    provider = Provider.objects.create(name="openai")
    LLMModel.objects.create(
        name="shared-name", llm_provider=provider, is_custom=True, org=org_a_ie
    )
    target_org = request.getfixturevalue(target_org_fixture)

    created = LLMModelStrategy().create_entity(
        _llm_model_payload("shared-name"), IDMapper(), org_id=target_org.id
    )

    assert (created.name == "shared-name") is keeps_name
    assert created.org_id == target_org.id


@pytest.mark.django_db
def test_llm_model_import_without_an_org_falls_back_to_the_default_org(default_org):
    """org=NULL with is_custom=True would be invisible to every org and immutable."""
    Provider.objects.create(name="openai")

    created = LLMModelStrategy().create_entity(_llm_model_payload("no-org"), IDMapper())

    assert created.org_id == default_org.id
    assert created.is_custom is True


@pytest.mark.django_db
def test_llm_model_import_cannot_mint_a_predefined_row(org_a_ie):
    Provider.objects.create(name="openai")

    created = LLMModelStrategy().create_entity(
        _llm_model_payload("sneaky", predefined=True), IDMapper(), org_id=org_a_ie.id
    )

    assert created.predefined is False
    assert created.is_custom is True
    assert created.org_id == org_a_ie.id


# ──────────────────────────────────────────
# Reuse lookups compare only the fields the strategy names
# ──────────────────────────────────────────
#
# An import file is untrusted. Whether an entry is reused or created is reported
# back to the importer, so a key of the file that reached the reuse lookup as an
# ORM keyword (a path across relations, such as
# `llm_configs__connection__base_url__startswith`) would answer a yes/no question
# about another organization's rows.

SHARED_TAG_NAME = "shared-tag"
BETA_PRIVATE_TEXT = "beta private text"
BETA_PRIVATE_URL = "https://beta-private.example/v1"


def _agent_tagged_in(org, provider):
    tag = AgentTag.objects.create(name=SHARED_TAG_NAME)
    agent = Agent.objects.create(role=BETA_PRIVATE_TEXT, goal="goal", backstory="backstory", org=org)
    agent.tags.add(tag)
    return tag, "agent__role__startswith", "beta private", "acme guess"


def _graph_tagged_in(org, provider):
    tag = GraphTag.objects.create(name=SHARED_TAG_NAME)
    graph = Graph.objects.create(name=BETA_PRIVATE_TEXT, org=org)
    graph.tags.add(tag)
    return tag, "graph__name__startswith", "beta private", "acme guess"


def _llm_model_tagged_in(org, provider):
    tag = LLMModelTag.objects.create(name=SHARED_TAG_NAME)
    model = LLMModel.objects.create(
        name=BETA_PRIVATE_TEXT, llm_provider=provider, is_custom=True, org=org
    )
    model.tags.add(tag)
    return tag, "llm_models__name__startswith", "beta private", "acme guess"


def _embedding_model_tagged_in(org, provider):
    tag = EmbeddingModelTag.objects.create(name=SHARED_TAG_NAME)
    model = EmbeddingModel.objects.create(
        name=BETA_PRIVATE_TEXT, embedding_provider=provider, is_custom=True, org=org
    )
    model.tags.add(tag)
    return tag, "embedding_models__name__startswith", "beta private", "acme guess"


def _llm_config_tagged_in(org, provider):
    tag = LLMConfigTag.objects.create(name=SHARED_TAG_NAME)
    model = LLMModel.objects.create(name="gpt-4o", llm_provider=provider)
    config = LLMConfig.objects.create(
        custom_name="beta config", model=model, org=org, connection={"base_url": BETA_PRIVATE_URL}
    )
    config.tags.add(tag)
    return (
        tag,
        "llm_configs__connection__base_url__startswith",
        "https://beta-private",
        "https://acme-guess",
    )


# Each tag type, with a row of another organization carrying the tag and the
# lookup path from the tag into that row.
TAG_CASES = {
    "agent-tag": (EntityType.AGENT_TAG, _agent_tagged_in),
    "graph-tag": (EntityType.GRAPH_TAG, _graph_tagged_in),
    "llm-model-tag": (EntityType.LLM_MODEL_TAG, _llm_model_tagged_in),
    "embedding-model-tag": (EntityType.EMBEDDING_MODEL_TAG, _embedding_model_tagged_in),
    "llm-config-tag": (EntityType.LLM_CONFIG_TAG, _llm_config_tagged_in),
}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "entity_type", [entity_type for entity_type, _ in TAG_CASES.values()], ids=TAG_CASES.keys()
)
@pytest.mark.parametrize(
    "entry_change, reused",
    [
        ({}, True),
        ({"predefined": True}, False),
        # A key the tag has no column for: a file from a newer version, or a forged one.
        ({"bogus": 1}, True),
    ],
    ids=["same-entry", "other-predefined", "unknown-key"],
)
def test_tag_reuse_compares_name_and_predefined(entity_type, entry_change, reused, acme):
    strategy = _get_strategy(entity_type)
    tag = strategy.model_class.objects.create(name=SHARED_TAG_NAME, predefined=False)
    entry = {**strategy.export_entity(tag), **entry_change}

    found = strategy.find_existing(entry, IDMapper(), org_id=acme.id)

    assert found == (tag if reused else None)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "entity_type, tag_a_row_of", TAG_CASES.values(), ids=TAG_CASES.keys()
)
def test_tag_reuse_does_not_answer_a_lookup_path_into_another_org(
    entity_type, tag_a_row_of, acme, beta, openai_provider
):
    tag, crafted_key, right_guess, wrong_guess = tag_a_row_of(beta, openai_provider)
    # The path does tell the guesses apart; reuse must not let it.
    tag_model = type(tag)
    assert tag_model.objects.filter(pk=tag.pk, **{crafted_key: right_guess}).exists()
    assert not tag_model.objects.filter(pk=tag.pk, **{crafted_key: wrong_guess}).exists()
    strategy = _get_strategy(entity_type)
    entry = {"id": 1, "name": SHARED_TAG_NAME, "predefined": False}

    found = {
        guess: strategy.find_existing({**entry, crafted_key: guess}, IDMapper(), org_id=acme.id)
        for guess in (right_guess, wrong_guess)
    }

    assert found == {right_guess: tag, wrong_guess: tag}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "entity_type, model_fixture, config_class, reverse_name",
    [
        (EntityType.LLM_MODEL, "gpt_4o_llm", LLMConfig, "llmconfig"),
        (EntityType.EMBEDDING_MODEL, "embedding_model", EmbeddingConfig, "embeddingconfig"),
    ],
    ids=["llm-model", "embedding-model"],
)
def test_builtin_model_reuse_does_not_answer_a_lookup_path_into_another_orgs_config(
    request, entity_type, model_fixture, config_class, reverse_name, acme, beta
):
    builtin_model = request.getfixturevalue(model_fixture)
    config_class.objects.create(
        custom_name="beta config",
        model=builtin_model,
        org=beta,
        connection={"base_url": BETA_PRIVATE_URL},
    )
    right_guess = {
        f"{reverse_name}__org_id": beta.id,
        f"{reverse_name}__connection__base_url__startswith": "https://beta-private",
    }
    wrong_guess = {**right_guess, f"{reverse_name}__connection__base_url__startswith": "https://acme"}
    # The path does tell the guesses apart; reuse must not let it.
    model_class = type(builtin_model)
    assert model_class.objects.filter(pk=builtin_model.pk, **right_guess).exists()
    assert not model_class.objects.filter(pk=builtin_model.pk, **wrong_guess).exists()
    strategy = _get_strategy(entity_type)
    entry = dict(strategy.export_entity(builtin_model))

    found_for_right_guess = strategy.find_existing(
        {**entry, **right_guess}, IDMapper(), org_id=acme.id
    )
    found_for_wrong_guess = strategy.find_existing(
        {**entry, **wrong_guess}, IDMapper(), org_id=acme.id
    )

    assert found_for_right_guess == builtin_model
    assert found_for_wrong_guess == builtin_model


# Each provider-model type: how to create one, and a change to a field its reuse compares.
# The LLM model's change is a null: a file whose compared field is null matches only a
# row holding null there, never one with any value.
PROVIDER_MODEL_CASES = {
    "llm-model": (
        EntityType.LLM_MODEL,
        lambda provider, **owner: LLMModel.objects.create(
            name="reuse-model", llm_provider=provider, description="about", **owner
        ),
        {"description": None},
    ),
    "embedding-model": (
        EntityType.EMBEDDING_MODEL,
        lambda provider, **owner: EmbeddingModel.objects.create(
            name="reuse-model", embedding_provider=provider, **owner
        ),
        {"is_visible": False},
    ),
    "realtime-model": (
        EntityType.REALTIME_MODEL,
        lambda provider, **owner: RealtimeModel.objects.create(
            name="reuse-model", provider=provider, **owner
        ),
        {"name": "another-model"},
    ),
    "realtime-transcription-model": (
        EntityType.REALTIME_TRANSCRIPTION_MODEL,
        lambda provider, **owner: RealtimeTranscriptionModel.objects.create(
            name="reuse-model", provider=provider, **owner
        ),
        {"name": "another-model"},
    ),
}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "entity_type, create_model, compared_change",
    PROVIDER_MODEL_CASES.values(),
    ids=PROVIDER_MODEL_CASES.keys(),
)
@pytest.mark.parametrize(
    "owning_org_fixture, reused",
    [(None, True), ("acme", True), ("beta", False)],
    ids=["built-in", "custom-of-importing-org", "custom-of-another-org"],
)
def test_provider_model_reuses_its_own_export_only_while_compared_fields_match(
    request,
    entity_type,
    create_model,
    compared_change,
    owning_org_fixture,
    reused,
    acme,
    openai_provider,
):
    # The import runs as acme. A custom model of another organization is never
    # reused, even when its export is otherwise identical: acme gets its own copy.
    owner = (
        {"is_custom": True, "org": request.getfixturevalue(owning_org_fixture)}
        if owning_org_fixture
        else {}
    )
    model = create_model(openai_provider, **owner)
    strategy = _get_strategy(entity_type)
    entry = dict(strategy.export_entity(model))

    assert strategy.find_existing(entry, IDMapper(), org_id=acme.id) == (model if reused else None)
    assert strategy.find_existing({**entry, **compared_change}, IDMapper(), org_id=acme.id) is None


def _a_different_value(value):
    if isinstance(value, bool):
        return not value
    if isinstance(value, int):
        return value + 987654
    if isinstance(value, str):
        return f"{value} changed"
    if isinstance(value, list):
        return [*value, 987654]
    if value is None:
        return "changed"
    raise AssertionError(f"no different value defined for {value!r}")


# Each tag and provider-model type: how to create a row of acme, and the exported keys
# its reuse lookup deliberately leaves out. The id is the source system's primary key;
# the tags are ids of other entries, which the import maps on its own.
EXPORT_PARITY_CASES = {
    **{
        case_id: (
            entity_type,
            lambda strategy, provider, org: strategy.model_class.objects.create(
                name=SHARED_TAG_NAME, predefined=False
            ),
            {"id"},
        )
        for case_id, (entity_type, _) in TAG_CASES.items()
    },
    **{
        case_id: (
            entity_type,
            lambda strategy, provider, org, create_model=create_model: create_model(
                provider, is_custom=True, org=org
            ),
            {"id", "tags"},
        )
        for case_id, (entity_type, create_model, _) in PROVIDER_MODEL_CASES.items()
    },
}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "entity_type, create_row, not_compared",
    EXPORT_PARITY_CASES.values(),
    ids=EXPORT_PARITY_CASES.keys(),
)
def test_every_exported_field_takes_part_in_the_reuse_lookup(
    entity_type, create_row, not_compared, acme, openai_provider
):
    # Rule: every exported column takes part in the reuse lookup, so a new column
    # cannot be exported without being compared. The export serializers emit every
    # column (fields="__all__" / exclude=[...]) while the lookup names its fields by
    # hand: a column the lookup missed would let an import reuse a row that differs
    # in it. A field counts as compared when changing it alone stops the reuse; the
    # provider is compared through provider_name.
    strategy = _get_strategy(entity_type)
    entry = dict(strategy.export_entity(create_row(strategy, openai_provider, acme)))
    assert strategy.find_existing(entry, IDMapper(), org_id=acme.id) is not None

    compared = {
        key
        for key, value in entry.items()
        if strategy.find_existing(
            {**entry, key: _a_different_value(value)}, IDMapper(), org_id=acme.id
        )
        is None
    }

    expected = set(entry) - not_compared
    assert compared == expected, (
        f"exported but not compared: {sorted(expected - compared)}; "
        f"compared but meant to be left out: {sorted(compared - expected)}"
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "entity_type, config_fixture",
    [
        (EntityType.LLM_CONFIG, "llm_config_to_export"),
        (EntityType.EMBEDDING_CONFIG, "embedding_config"),
    ],
    ids=["llm-config", "embedding-config"],
)
@pytest.mark.parametrize(
    "entry_change, reused",
    [
        ({}, True),
        # Columns an export never carries, with values no config here holds.
        ({"api_key_secret_id": 987654}, True),
        ({"created_by_id": 987654}, True),
        ({"model_id": 987654}, True),
        ({"created_at": "2001-01-01T00:00:00+00:00"}, True),
        ({"org_id": 987654}, True),
        # A column the import writes.
        ({"custom_name": "another name"}, False),
    ],
    ids=[
        "exported-entry",
        "secret-column",
        "author-column",
        "model-column",
        "creation-time",
        "org-column",
        "other-custom-name",
    ],
)
def test_config_reuse_compares_only_the_columns_the_import_writes(
    request, export_service, default_org, entity_type, config_fixture, entry_change, reused
):
    config = request.getfixturevalue(config_fixture)
    export_data = _export(export_service, entity_type, config)
    entry = {**export_data[entity_type][0], **entry_change}

    found = _get_strategy(entity_type).find_existing(
        entry, _build_identity_mapper(export_data), org_id=default_org.id
    )

    assert found == (config if reused else None)
