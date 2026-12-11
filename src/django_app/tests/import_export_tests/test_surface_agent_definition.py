"""
Round-trip import/export tests for the Surface and AgentDefinition strategies.
"""

import pytest

from tests.fixtures import *  # noqa: F401,F403

from rbac.models import Organization
from tables.models import McpTool
from ai_models.models import LLMConfig
from agents.models import (
    AgentDefinition,
    AgentDefaultSurface,
    Surface,
    SurfacePythonTool,
    SurfaceMcpTool,
    ToolMode,
    SurfacePlace,
)
from tables.constants.organization_constants import DEFAULT_ORGANIZATION_NAME
from tables.import_export.enums import EntityType
from tables.import_export.id_mapper import IDMapper
from tables.import_export.services.export_service import ExportService
from tables.import_export.services.import_service import ImportService
from tables.import_export.registry import entity_registry
from tests.helpers import UNRESTRICTED_EXPORT_POLICY


@pytest.fixture
def export_service():
    return ExportService(entity_registry)


@pytest.fixture
def import_service():
    return ImportService(entity_registry)


@pytest.fixture
def default_org(db):
    return Organization.objects.get_or_create(name=DEFAULT_ORGANIZATION_NAME)[0]


@pytest.fixture
def mcp_tool(default_org):
    return McpTool.objects.create(
        org=default_org,
        name="mcp_tool_1",
        transport="https://example.com/mcp",
        tool_name="search",
    )


@pytest.fixture
def surface_agent_seeded_db(rich_seeded_db, default_org, mcp_tool):
    """
    Builds an AgentDefinition owning one Surface (with a python + mcp tool row)
    plus a second, unowned Surface assigned to the agent as its default surface
    for the "flow" place.
    """
    agent_def = AgentDefinition.objects.create(
        org=default_org,
        name="agent_def_1",
        description="description",
        instruction_list=[{"name": "Instruction_1.md", "content": "instructions"}],
        llm_config=rich_seeded_db["llm_config"],
    )

    owned_surface = Surface.objects.create(
        org=default_org,
        name="owned_surface_1",
        instructions="owned surface instructions",
        owner_agent=agent_def,
    )
    SurfacePythonTool.objects.create(
        surface=owned_surface,
        python_tool=rich_seeded_db["python_code_tool"],
        mode=ToolMode.DENY,
    )
    SurfaceMcpTool.objects.create(
        surface=owned_surface,
        mcp_tool=mcp_tool,
        mode=ToolMode.ALLOW,
    )

    default_surface = Surface.objects.create(
        org=default_org,
        name="default_surface_1",
        instructions="default surface instructions",
    )
    SurfacePythonTool.objects.create(
        surface=default_surface,
        python_tool=rich_seeded_db["python_code_tool"],
        mode=ToolMode.ALLOW,
    )

    AgentDefaultSurface.objects.create(
        agent_definition=agent_def,
        surface=default_surface,
        place=SurfacePlace.FLOW,
    )

    return {
        "agent_def": agent_def,
        "owned_surface": owned_surface,
        "default_surface": default_surface,
    }


@pytest.mark.django_db
def test_surface_round_trip_creates_an_unowned_copy_with_its_tool_modes(
    surface_agent_seeded_db, export_service, import_service
):
    """A Surface travels with its tool rows (and modes) but never with its owner agent."""
    owned_surface = surface_agent_seeded_db["owned_surface"]
    export_data = export_service.export_entities(
        EntityType.SURFACE, [owned_surface.id], policy=UNRESTRICTED_EXPORT_POLICY
    ).data
    assert EntityType.AGENT_DEFINITION not in export_data
    surface_count_before = Surface.objects.count()
    agent_definition_count_before = AgentDefinition.objects.count()

    id_mapper, _ = import_service.import_data(export_data, EntityType.SURFACE)

    assert Surface.objects.count() == surface_count_before + 1
    assert AgentDefinition.objects.count() == agent_definition_count_before
    new_surface = Surface.objects.get(id=id_mapper.get_new_ids(EntityType.SURFACE)[0])
    assert new_surface.id != owned_surface.id
    assert new_surface.name == "owned_surface_1 #2"
    assert new_surface.owner_agent is None
    assert new_surface.org_id == owned_surface.org_id
    assert new_surface.instructions == "owned surface instructions"
    assert new_surface.python_tools.get().mode == ToolMode.DENY
    assert new_surface.mcp_tools.get().mode == ToolMode.ALLOW


@pytest.mark.django_db
def test_agent_definition_round_trip_copies_owned_surfaces_and_reuses_shared_ones(
    surface_agent_seeded_db, export_service, import_service
):
    """The new agent owns its own copy of each owned surface, reuses the shared
    default surface and the LLM config, and the original keeps its ownership."""
    agent_def = surface_agent_seeded_db["agent_def"]
    owned_surface = surface_agent_seeded_db["owned_surface"]
    default_surface = surface_agent_seeded_db["default_surface"]
    export_data = export_service.export_entities(
        EntityType.AGENT_DEFINITION, [agent_def.id], policy=UNRESTRICTED_EXPORT_POLICY
    ).data
    agent_definition_count_before = AgentDefinition.objects.count()
    surface_count_before = Surface.objects.count()
    llm_config_count_before = LLMConfig.objects.count()

    id_mapper, _ = import_service.import_data(export_data, EntityType.AGENT_DEFINITION)

    assert AgentDefinition.objects.count() == agent_definition_count_before + 1
    assert Surface.objects.count() == surface_count_before + 1
    assert LLMConfig.objects.count() == llm_config_count_before
    new_agent_def = AgentDefinition.objects.get(
        id=id_mapper.get_new_ids(EntityType.AGENT_DEFINITION)[0]
    )
    assert new_agent_def.id != agent_def.id
    assert new_agent_def.llm_config_id == id_mapper.get(
        EntityType.LLM_CONFIG, agent_def.llm_config_id
    )

    surface_copy = Surface.objects.get(id=id_mapper.get(EntityType.SURFACE, owned_surface.id))
    assert surface_copy.id != owned_surface.id
    assert surface_copy.owner_agent_id == new_agent_def.id
    assert surface_copy.instructions == "owned surface instructions"
    owned_surface.refresh_from_db()
    assert owned_surface.owner_agent_id == agent_def.id

    default_surface_row = new_agent_def.default_surfaces.get()
    assert default_surface_row.place == SurfacePlace.FLOW
    assert default_surface_row.surface_id == default_surface.id


@pytest.mark.django_db
@pytest.mark.parametrize(
    "entity_type, instance_key",
    [
        (EntityType.SURFACE, "owned_surface"),
        (EntityType.AGENT_DEFINITION, "agent_def"),
    ],
)
def test_create_entity_without_org_id_lands_in_the_is_default_org(
    surface_agent_seeded_db, export_service, default_org, entity_type, instance_key
):
    """Resolving the default org by its configured name used to fail with a 500
    once the org was renamed; the is_default org is used instead."""
    instance = surface_agent_seeded_db[instance_key]
    default_org.name = "Renamed Default Org"
    default_org.is_default = True
    default_org.save(update_fields=["name", "is_default"])
    entity_data = export_service.export_entities(
        entity_type, [instance.id], policy=UNRESTRICTED_EXPORT_POLICY
    ).data[entity_type][0]

    created = entity_registry.get_strategy(entity_type).create_entity(entity_data, IDMapper())

    assert created.org_id == default_org.id
