"""EntityReferenceGuard: what a write that sets references by id, past any serializer field, needs.

The custom role "Support" may View flows and agents by default. An own rule gives it Run
on the flow "Refund bot"; "Order status" has no rule, so it cannot be run; an own rule
with no actions hides the flow "Payroll" and the agent "Payroll agent".
"""

from types import SimpleNamespace

import pytest
from agents.models import AgentDefinition

from rbac.access.entity_permissions.errors import EntityPermissionDeniedError
from rbac.access.entity_permissions.reference_guard import EntityReferenceGuard
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.import_export.enums import EntityType
from tables.import_export.id_mapper import IDMapper
from tables.models import Graph
from tests.entity_permission_fixtures import give_rule, make_role
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

READ, USE = Permission.READ, Permission.USE


@pytest.fixture
def items(acme):
    return SimpleNamespace(
        runnable_flow=Graph.objects.create(name="Refund bot", org=acme),
        view_only_flow=Graph.objects.create(name="Order status", org=acme),
        hidden_flow=Graph.objects.create(name="Payroll", org=acme),
        agent=AgentDefinition.objects.create(name="Order agent", org=acme),
        hidden_agent=AgentDefinition.objects.create(name="Payroll agent", org=acme),
    )


@pytest.fixture
def guard(django_user_model, acme, items):
    role = make_role(
        acme,
        "Support",
        **{ResourceType.FLOWS.value: int(READ), ResourceType.AGENTS.value: int(READ)},
    )
    give_rule(role, items.runnable_flow, READ | USE)
    give_rule(role, items.hidden_flow, 0)
    give_rule(role, items.hidden_agent, 0)
    user = django_user_model.objects.create_user(email="support@example.com", password="x")
    OrganizationUser.objects.create(user=user, org=acme, role=role)
    return EntityReferenceGuard(EntityPermissionResolver.for_user(user, acme.id))


@pytest.mark.django_db
def test_new_references_are_refused_all_together_naming_every_item(guard, items):
    with pytest.raises(EntityPermissionDeniedError) as refusal:
        guard.assert_may_reference(
            {
                "flow": [items.runnable_flow.id, items.view_only_flow.id, items.hidden_flow.id],
                "agent": [items.agent.id, items.hidden_agent.id],
            }
        )

    assert refusal.value.extra_response_data["denied_entities"] == [
        {"entity_type": "flow", "id": items.view_only_flow.id, "name": "Order status", "action": "use"},
        # Out of the caller's sight: named, as a reference to it shows its name, without its id.
        {"entity_type": "flow", "id": None, "name": "Payroll", "action": "read"},
        {"entity_type": "flow", "id": None, "name": "Payroll", "action": "use"},
        {"entity_type": "agent", "id": None, "name": "Payroll agent", "action": "read"},
    ]


@pytest.mark.django_db
def test_references_the_item_already_holds_need_nothing_and_cost_one_query_per_kind(
    guard, items, django_assert_num_queries
):
    with django_assert_num_queries(0):
        guard.assert_may_reference(
            {"flow": [items.hidden_flow.id], "agent": [items.hidden_agent.id]},
            already_referenced={"flow": [items.hidden_flow.id], "agent": [items.hidden_agent.id]},
        )
    # The role was resolved when the guard was built; each kind with a new reference is one query.
    with django_assert_num_queries(2):
        guard.assert_may_reference(
            {
                "flow": [items.hidden_flow.id, items.runnable_flow.id],
                "agent": [items.hidden_agent.id, items.agent.id],
            },
            already_referenced={"flow": [items.hidden_flow.id], "agent": [items.hidden_agent.id]},
        )


@pytest.mark.django_db
def test_an_importer_writes_only_where_its_references_are_checked_before_commit(guard, items, acme):
    """An importer's mapper refuses to note a reference outside `_writing`, so no import or
    restore can write rows whose references are never checked; inside it, a refused
    reference rolls the whole write back."""
    id_mapper = IDMapper._for_importer(guard._resolver)
    flow_reference = {EntityType.GRAPH: [items.view_only_flow.id]}

    with pytest.raises(RuntimeError):
        id_mapper._note_references(flow_reference)
    with pytest.raises(EntityPermissionDeniedError) as refusal:
        with id_mapper._writing():
            Graph.objects.create(name="Imported flow", org=acme)
            id_mapper._note_references(flow_reference)

    assert refusal.value.extra_response_data["denied_entities"] == [
        {"entity_type": "flow", "id": items.view_only_flow.id, "name": "Order status", "action": "use"}
    ]
    assert not Graph.objects.filter(name="Imported flow").exists()
