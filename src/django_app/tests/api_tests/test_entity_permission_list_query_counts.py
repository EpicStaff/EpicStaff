"""A list costs no query per row for a custom role with its own rules on single items.

The role "Support" views flows, agents, tools, knowledge sources, secrets and surfaces by
default. It holds an own View rule on one listed item and an own rule without actions on
another, which the list leaves out; a surface follows the agent that owns it. Twice the rows cost
the same number of queries, once the first request has filled the caches a process keeps.
"""

from collections.abc import Callable
from typing import NamedTuple

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from agents.models import AgentDefinition
from agents.models.surface_models import Surface
from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tests.entity_permission_fixtures import (
    ITEM_FACTORIES,
    client_of,
    give_rule,
    make_role,
    stocked,
)
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

READ = int(Permission.READ)


def _surface_of_its_own_agent(org, name):
    return Surface.objects.create(
        name=name,
        org=org,
        owner_agent=AgentDefinition.objects.create(name=f"{name} owner", org=org),
    )


class _ListUnderTest(NamedTuple):
    url: str
    make_row: Callable
    # The item whose rule decides for a row.
    ruled_item_of: Callable = lambda row: row
    id_key: str = "id"


LISTS = {
    "flows": _ListUnderTest("/api/graphs/", ITEM_FACTORIES["flow"]),
    "flows light": _ListUnderTest("/api/graph-light/", ITEM_FACTORIES["flow"]),
    "secrets": _ListUnderTest("/api/secrets/", ITEM_FACTORIES["secret"]),
    "agents": _ListUnderTest("/api/agent-definitions/", ITEM_FACTORIES["agent"]),
    "python tools": _ListUnderTest("/api/python-code-tool/", ITEM_FACTORIES["python_tool"]),
    "MCP tools": _ListUnderTest("/api/mcp-tools/", ITEM_FACTORIES["mcp_tool"]),
    "knowledge sources": _ListUnderTest(
        "/api/source-collections/", ITEM_FACTORIES["knowledge_source"], id_key="collection_id"
    ),
    "surfaces": _ListUnderTest(
        "/api/surfaces/", _surface_of_its_own_agent, ruled_item_of=lambda row: row.owner_agent
    ),
}


@pytest.fixture
def support(django_user_model, acme):
    resource_types = [
        ResourceType.FLOWS,
        ResourceType.AGENTS,
        ResourceType.TOOLS,
        ResourceType.KNOWLEDGE_SOURCES,
        ResourceType.SECRETS,
        ResourceType.SURFACES,
    ]
    role = make_role(
        acme, "Support", **{resource_type.value: READ for resource_type in resource_types}
    )
    user = django_user_model.objects.create_user(
        email="support@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=role)
    return role, client_of(user, acme)


def _listed(client, listed: _ListUnderTest) -> tuple[int, set[int]]:
    """Return how many queries the list ran and the ids of its rows."""
    with CaptureQueriesContext(connection) as queries:
        response = client.get(listed.url)
    assert response.status_code == 200, response.content
    body = response.json()
    rows = body["results"] if isinstance(body, dict) else body
    return len(queries), {row[listed.id_key] for row in rows}


@pytest.mark.django_db
@pytest.mark.parametrize("list_name", LISTS)
def test_a_list_under_own_rules_costs_no_query_per_row(acme, support, list_name):
    listed = LISTS[list_name]
    role, client = support
    hidden = listed.make_row(acme, "Hidden")
    give_rule(role, listed.ruled_item_of(hidden), 0)
    viewed_by_its_rule = listed.make_row(acme, "Viewed by its rule")
    give_rule(role, listed.ruled_item_of(viewed_by_its_rule), READ)
    first_rows = [listed.make_row(acme, f"First {number}") for number in range(2)]
    _listed(client, listed)

    few_queries, few_ids = _listed(client, listed)
    second_rows = [listed.make_row(acme, f"Second {number}") for number in range(2)]
    many_queries, many_ids = _listed(client, listed)

    assert many_queries == few_queries
    assert {viewed_by_its_rule.pk, *(row.pk for row in first_rows)} <= few_ids
    assert {row.pk for row in second_rows} <= many_ids
    assert hidden.pk not in many_ids


@pytest.mark.django_db
def test_the_collection_list_shows_each_collection_its_own_rags(acme, support):
    _, client = support
    stocked_ones = [stocked(acme, name) for name in ("Refunds", "Payroll")]
    without_rags = ITEM_FACTORIES["knowledge_source"](acme, "Empty")

    response = client.get(LISTS["knowledge sources"].url)

    assert response.status_code == 200, response.content
    shown = {row["collection_id"]: row["rag_configurations"] for row in response.json()}
    assert shown == {
        **{
            one.collection.pk: [
                {"rag_id": one.naive_rag.pk, "rag_type": "naive", "status": "new"},
                {"rag_id": one.graph_rag.pk, "rag_type": "graph", "status": "new"},
            ]
            for one in stocked_ones
        },
        without_rags.pk: [],
    }
