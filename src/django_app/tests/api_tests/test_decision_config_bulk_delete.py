"""API tests for the decision model config bulk delete: the route exists, is permission-gated and org-scoped."""

import pytest

from rbac.models import Organization
from rbac.models.enums import Permission, ResourceType
from ai_models.models import DecisionConfig
from tables.models import Graph
from tables.models.graph_models import (
    ClassificationDecisionTableNode,
    ClassificationDecisionTablePrompt,
)
from tests.api_tests.bulk_delete_helpers import binned_ids, custom_role_client, org_admin_client

ROUTE = "/api/decision-configs/bulk-delete/"


@pytest.fixture
def org_a(db):
    return Organization.objects.create(name="Org A")


@pytest.fixture
def org_b(db):
    return Organization.objects.create(name="Org B")


@pytest.mark.django_db
def test_bulk_delete_route_moves_a_config_to_the_recycle_bin(django_user_model, org_a):
    client = org_admin_client(django_user_model, org_a, "admin@example.com")
    config = DecisionConfig.objects.create(org=org_a, custom_name="cfg", provider="llm")

    resp = client.post(ROUTE, {"ids": [config.id]}, format="json")

    assert resp.status_code == 200, resp.data
    assert resp.data["deleted_ids"] == [config.id]
    assert resp.data["deleted_count"] == 1
    assert not DecisionConfig.objects.filter(id=config.id).exists()
    assert binned_ids(client, "decision-configs") == {config.id}


@pytest.mark.django_db
def test_bulk_delete_requires_delete_permission(django_user_model, org_a):
    client = custom_role_client(
        django_user_model,
        org_a,
        "reader@example.com",
        **{ResourceType.LLM_CONFIGS: Permission.READ},
    )
    config = DecisionConfig.objects.create(org=org_a, custom_name="cfg", provider="llm")

    resp = client.post(ROUTE, {"ids": [config.id]}, format="json")

    assert resp.status_code == 403
    assert DecisionConfig.objects.filter(id=config.id).exists()


@pytest.mark.django_db
def test_bulk_delete_another_orgs_config_is_not_found(django_user_model, org_a, org_b):
    client = org_admin_client(django_user_model, org_a, "admin@example.com")
    other = DecisionConfig.objects.create(org=org_b, custom_name="other", provider="llm")

    resp = client.post(ROUTE, {"ids": [other.id]}, format="json")

    assert resp.status_code == 207, resp.data
    assert resp.data["not_found_ids"] == [other.id]
    assert DecisionConfig.objects.filter(id=other.id).exists()


@pytest.mark.django_db
def test_dry_run_lists_flows_using_the_config(django_user_model, org_a):
    client = org_admin_client(django_user_model, org_a, "admin@example.com")
    config = DecisionConfig.objects.create(org=org_a, custom_name="cfg", provider="llm")
    graph = Graph.objects.create(name="Lead flow", org=org_a)
    node = ClassificationDecisionTableNode.objects.create(graph=graph, node_name="cdt")
    ClassificationDecisionTablePrompt.objects.create(
        cdt_node=node, prompt_key="p1", kind="decision", decision_config=config
    )

    resp = client.post(f"{ROUTE}?dry_run=true", {"ids": [config.id]}, format="json")

    assert resp.status_code == 200, resp.data
    usage = resp.data["usage"][str(config.id)]
    flows = next(s for s in usage["by_resource_type"] if s["resource_type"] == "flows")
    assert flows["visible_sample"] == [
        {"resource_type": "flows", "id": graph.id, "name": "Lead flow"}
    ]
