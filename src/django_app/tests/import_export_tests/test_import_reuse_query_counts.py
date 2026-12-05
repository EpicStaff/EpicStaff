"""Mapping a file onto existing rows costs an importer no query per row beyond a trusted import's.

The importer's role "Importer" views agents by default and holds an own rule without
actions on one agent, so its actions on an item are read from the rule table. The mask
of each candidate travels in the lookup that finds it, and an existing surface is judged
for its file access once per import.
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from agents.models import AgentDefinition, Surface
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.import_export.constants import OWNED_SURFACE_ENTRIES_KEY
from tables.import_export.enums import EntityType
from tables.import_export.id_mapper import IDMapper
from tables.import_export.registry import entity_registry
from tests.entity_permission_fixtures import give_rule, make_role
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


@pytest.fixture
def importer_role(django_user_model, acme):
    """The role of a member that views agents and has an own rule on one, and the member."""
    role = make_role(acme, "Importer", **{ResourceType.AGENTS.value: int(Permission.READ)})
    give_rule(role, AgentDefinition.objects.create(org=acme, name="Ruled out"), 0)
    user = django_user_model.objects.create_user(
        email="importer@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=role)
    return role, user


@pytest.fixture
def importer(importer_role, acme):
    """The importer's actions on single items, as the role stands when it is asked for."""
    return EntityPermissionResolver.for_user(importer_role[1], acme.id)


def _agent_entry(org, name: str) -> dict:
    """The file's entry of an agent that matches a stored agent named `name` with no surfaces."""
    template = AgentDefinition.objects.create(org=org, name="template")
    scalars = {
        key: value
        for key, value in entity_registry.get_strategy(EntityType.AGENT_DEFINITION)
        .export_entity(template)
        .items()
        if key not in ("id", "name")
    }
    template.delete()
    return {
        **scalars,
        "id": 1,
        "name": name,
        "owned_surfaces": [],
        "default_surfaces": [],
        OWNED_SURFACE_ENTRIES_KEY: [],
    }


SURFACE_ENTRY = {
    "id": 1,
    "name": "Shared",
    "instructions": "same",
    "tools": {EntityType.PYTHON_CODE_TOOL: [], EntityType.MCP_TOOL: []},
}


def _reused(entity_type, entries, id_mapper, org) -> tuple[list, int]:
    """Return the rows the entries are mapped onto and the queries it took."""
    strategy = entity_registry.get_strategy(entity_type)
    with CaptureQueriesContext(connection) as captured:
        found = [strategy._find_reusable(entry, id_mapper, org.id) for entry in entries]
    return found, len(captured)


@pytest.mark.django_db
def test_reusing_agents_costs_an_importer_what_it_costs_a_trusted_import(acme, importer):
    entries = [_agent_entry(acme, f"Agent {number}") for number in range(3)]
    agents = [AgentDefinition.objects.create(org=acme, name=f"Agent {number}") for number in range(3)]
    _reused(EntityType.AGENT_DEFINITION, entries[:1], IDMapper._for_importer(importer), acme)

    trusted_found, trusted_queries = _reused(EntityType.AGENT_DEFINITION, entries, IDMapper(), acme)
    found, queries = _reused(
        EntityType.AGENT_DEFINITION, entries, IDMapper._for_importer(importer), acme
    )

    assert found == trusted_found == agents
    assert queries == trusted_queries


@pytest.mark.django_db
def test_an_agent_the_importer_cannot_view_gives_way_to_a_viewable_copy(acme, importer_role):
    role, user = importer_role
    entry = _agent_entry(acme, "Agent")
    hidden = AgentDefinition.objects.create(org=acme, name="Agent")
    give_rule(role, hidden, 0)
    viewable_copy = AgentDefinition.objects.create(org=acme, name="Agent #2")
    importer = EntityPermissionResolver.for_user(user, acme.id)

    [trusted_found], _ = _reused(EntityType.AGENT_DEFINITION, [entry], IDMapper(), acme)
    [found], _ = _reused(EntityType.AGENT_DEFINITION, [entry], IDMapper._for_importer(importer), acme)

    assert trusted_found == hidden
    assert found == viewable_copy


@pytest.mark.django_db
def test_a_reused_surface_is_judged_once_per_import(acme, importer):
    surface = Surface.objects.create(org=acme, name="Shared", instructions="same")
    trusted = IDMapper()
    id_mapper = IDMapper._for_importer(importer)
    _reused(EntityType.SURFACE, [SURFACE_ENTRY], trusted, acme)
    _reused(EntityType.SURFACE, [SURFACE_ENTRY], id_mapper, acme)

    trusted_found, trusted_queries = _reused(EntityType.SURFACE, [SURFACE_ENTRY] * 3, trusted, acme)
    found, queries = _reused(EntityType.SURFACE, [SURFACE_ENTRY] * 3, id_mapper, acme)

    assert found == trusted_found == [surface] * 3
    assert queries == trusted_queries
