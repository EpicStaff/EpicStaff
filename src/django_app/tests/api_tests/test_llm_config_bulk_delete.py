"""API tests for LLMConfigReadWriteViewSet bulk delete, via BulkDeleteActionMixin.

LLMConfig has FOUR referencing resource-type buckets: AGENTS
(agents.AgentDefinition's two llm-config fields, merged), FLOWS
(ClassificationDecisionTableNode/Prompt + FlowAssistant, merged),
KNOWLEDGE_SOURCES (GraphRag.llm) and LLM_CONFIGS (DecisionConfig.llm_config). `blocked` is true if ANY bucket has a hidden
portion; each bucket's `visible_sample` is independent.

Usage is the preview payload: it is reported on `?dry_run=true` and returned
empty on a real delete, so tests read it from a preview and check the deletion
itself on a separate real call.
"""

import pytest

from agents.models import AgentDefinition
from tables.models import Graph
from ai_models.models import DefaultModels, LLMConfig, DecisionConfig
from ai_models.default_model_config import DefaultModelRole
from tables.models.flow_assistant_models import FlowAssistant
from tables.models.graph_models import (
    ClassificationDecisionTableNode,
    ClassificationDecisionTablePrompt,
)
from knowledge.models.collection_models import BaseRagType, SourceCollection
from knowledge.models.graphrag_models import GraphRag
from rbac.models import (
    Organization,
)
from rbac.models.enums import Permission, ResourceType
from tests.api_tests.bulk_delete_helpers import binned_ids, custom_role_client, org_admin_client


@pytest.fixture
def org_a(db):
    return Organization.objects.create(name="Org A")


@pytest.fixture
def org_b(db):
    return Organization.objects.create(name="Org B")


def _config(org, name="cfg"):
    return LLMConfig.objects.create(org=org, custom_name=name)


def _graph(org, name="g"):
    return Graph.objects.create(name=name, metadata={"nodes": [], "edges": []}, org=org)


def by_type(usage, resource_type):
    return next(
        s for s in usage["by_resource_type"] if s["resource_type"] == resource_type
    )


def _ref(resource_type, entity_id, name):
    return {"resource_type": resource_type, "id": entity_id, "name": name}


def _preview_usage(client, config_id):
    resp = client.post(
        "/api/llm-configs/bulk-delete/?dry_run=true",
        {"ids": [config_id]},
        format="json",
    )
    assert resp.data["dry_run"] is True, resp.data
    return resp.data["usage"][str(config_id)]


@pytest.mark.django_db
def test_bulk_delete_happy_path(django_user_model, org_a):
    client = org_admin_client(django_user_model, org_a, "admin@example.com")
    c1, c2 = _config(org_a, "c1"), _config(org_a, "c2")

    resp = client.post(
        "/api/llm-configs/bulk-delete/", {"ids": [c1.id, c2.id]}, format="json"
    )

    assert resp.status_code == 200, resp.data
    assert sorted(resp.data["deleted_ids"]) == sorted([c1.id, c2.id])
    assert not LLMConfig.objects.filter(id__in=[c1.id, c2.id]).exists()
    assert binned_ids(client, "llm-configs") == {c1.id, c2.id}


@pytest.mark.django_db
def test_bulk_delete_cross_org_id_not_found(django_user_model, org_a, org_b):
    client = org_admin_client(django_user_model, org_a, "admin@example.com")
    other = _config(org_b, "other")

    resp = client.post(
        "/api/llm-configs/bulk-delete/", {"ids": [other.id]}, format="json"
    )

    assert resp.status_code == 207, resp.data
    assert resp.data["not_found_ids"] == [other.id]


@pytest.mark.django_db
def test_bulk_delete_without_delete_permission_forbidden(django_user_model, org_a):
    client = custom_role_client(
        django_user_model,
        org_a,
        "viewer@example.com",
        **{ResourceType.LLM_CONFIGS: Permission.READ},
    )
    c = _config(org_a, "c")

    resp = client.post("/api/llm-configs/bulk-delete/", {"ids": [c.id]}, format="json")

    assert resp.status_code == 403
    assert LLMConfig.objects.filter(id=c.id).exists()


@pytest.mark.django_db
def test_bulk_delete_agents_bucket_visible_proceeds(django_user_model, org_a):
    client = org_admin_client(django_user_model, org_a, "admin@example.com")
    config = _config(org_a, "c")
    agent_def = AgentDefinition.objects.create(
        org=org_a, name="ad1", llm_config=config
    )

    agents_usage = by_type(_preview_usage(client, config.id), "agents")
    assert agents_usage["visible_count"] == 1
    assert agents_usage["visible_sample"] == [
        _ref("agents", agent_def.id, "ad1")
    ]
    # The preview deletes nothing.
    assert LLMConfig.objects.filter(id=config.id).exists()

    resp = client.post(
        "/api/llm-configs/bulk-delete/", {"ids": [config.id]}, format="json"
    )

    assert resp.status_code == 200, resp.data
    assert not LLMConfig.objects.filter(id=config.id).exists()
    agent_def.refresh_from_db()
    # In the recycle bin the config keeps its links, so a restore reconnects them.
    assert agent_def.llm_config_id == config.id


@pytest.mark.django_db
def test_bulk_delete_agents_bucket_hidden_blocked(django_user_model, org_a):
    client = custom_role_client(
        django_user_model,
        org_a,
        "deleter@example.com",
        **{ResourceType.LLM_CONFIGS: Permission.DELETE},
    )
    config = _config(org_a, "c")
    AgentDefinition.objects.create(org=org_a, name="hidden", llm_config=config)

    resp = client.post(
        "/api/llm-configs/bulk-delete/", {"ids": [config.id]}, format="json"
    )

    assert resp.status_code == 207, resp.data
    assert resp.data["skipped"] == [{"id": config.id, "reason": "in_use_restricted"}]
    assert LLMConfig.objects.filter(id=config.id).exists()
    usage = _preview_usage(client, config.id)
    assert usage["blocked"] is True
    # Nothing about the hidden agent reaches the wire -- not its name, not a count.
    assert by_type(usage, "agents") == {
        "resource_type": "agents",
        "visible_count": 0,
        "visible_sample": [],
        "truncated": False,
    }


@pytest.mark.django_db
def test_bulk_delete_flows_bucket_visible_proceeds(django_user_model, org_a):
    client = org_admin_client(django_user_model, org_a, "admin@example.com")
    config = _config(org_a, "c")
    graph = _graph(org_a, "flow")
    node = ClassificationDecisionTableNode.objects.create(
        graph=graph, default_llm_config=config
    )

    flows_usage = by_type(_preview_usage(client, config.id), "flows")
    assert flows_usage["visible_sample"] == [
        _ref("flows", graph.id, graph.name)
    ]

    resp = client.post(
        "/api/llm-configs/bulk-delete/", {"ids": [config.id]}, format="json"
    )

    assert resp.status_code == 200, resp.data
    node.refresh_from_db()
    assert node.default_llm_config_id == config.id


@pytest.mark.django_db
def test_bulk_delete_knowledge_sources_bucket_visible_and_hidden(
    django_user_model, org_a
):
    admin = org_admin_client(django_user_model, org_a, "admin@example.com")
    config = _config(org_a, "c")
    collection = SourceCollection.objects.create(org=org_a, collection_name="Docs")
    rag_type = BaseRagType.objects.create(
        source_collection=collection, rag_type=BaseRagType.RagType.GRAPH
    )
    GraphRag.objects.create(base_rag_type=rag_type, llm=config)

    ks_usage = by_type(_preview_usage(admin, config.id), "knowledge_sources")
    assert ks_usage["visible_sample"] == [
        _ref("knowledge_sources", collection.collection_id, "Docs")
    ]
    resp = admin.post(
        "/api/llm-configs/bulk-delete/", {"ids": [config.id]}, format="json"
    )
    assert resp.status_code == 200, resp.data

    # Same setup, but the deleting user has no KNOWLEDGE_SOURCES:READ -> blocked.
    config2 = _config(org_a, "c2")
    collection2 = SourceCollection.objects.create(org=org_a, collection_name="Docs2")
    rag_type2 = BaseRagType.objects.create(
        source_collection=collection2, rag_type=BaseRagType.RagType.GRAPH
    )
    GraphRag.objects.create(base_rag_type=rag_type2, llm=config2)
    deleter = custom_role_client(
        django_user_model,
        org_a,
        "deleter2@example.com",
        **{ResourceType.LLM_CONFIGS: Permission.DELETE},
    )
    resp2 = deleter.post(
        "/api/llm-configs/bulk-delete/", {"ids": [config2.id]}, format="json"
    )
    assert resp2.status_code == 207, resp2.data
    assert resp2.data["skipped"] == [{"id": config2.id, "reason": "in_use_restricted"}]


@pytest.mark.django_db
def test_preview_lists_the_linked_decision_configs_of_this_org(django_user_model, org_a, org_b):
    client = org_admin_client(django_user_model, org_a, "admin@example.com")
    config = _config(org_a, "c")
    linked = DecisionConfig.objects.create(
        org=org_a, custom_name="llm-decision", provider="llm", llm_config=config
    )
    DecisionConfig.objects.create(org=org_b, custom_name="foreign", provider="llm", llm_config=config)
    node = ClassificationDecisionTableNode.objects.create(graph=_graph(org_a, "flow"))
    ClassificationDecisionTablePrompt.objects.create(
        cdt_node=node, prompt_key="check", kind="decision", decision_config=linked
    )

    usage = _preview_usage(client, config.id)
    deleted = client.post("/api/llm-configs/bulk-delete/", {"ids": [config.id]}, format="json")

    reported = {bucket["resource_type"]: bucket for bucket in usage["by_resource_type"]}
    assert "llm_configs" in reported, list(reported)
    assert reported["llm_configs"]["visible_count"] == 1
    assert reported["llm_configs"]["visible_sample"] == [_ref("llm_configs", linked.id, "llm-decision")]
    # The flow reaches the config only through a decision model, which the entry above names.
    assert reported["flows"]["visible_count"] == 0
    assert usage["blocked"] is False
    assert deleted.status_code == 200, deleted.data
    linked.refresh_from_db()
    assert linked.llm_config_id == config.id


@pytest.mark.django_db
def test_bulk_delete_mixed_buckets_one_hidden_still_blocked(django_user_model, org_a):
    # Visible in AGENTS, hidden in KNOWLEDGE_SOURCES -> still blocked overall.
    client = custom_role_client(
        django_user_model,
        org_a,
        "deleter3@example.com",
        **{
            ResourceType.LLM_CONFIGS: Permission.DELETE,
            ResourceType.AGENTS: Permission.READ,
        },
    )
    config = _config(org_a, "c")
    agent = AgentDefinition.objects.create(org=org_a, name="r", llm_config=config)
    collection = SourceCollection.objects.create(org=org_a, collection_name="Docs")
    rag_type = BaseRagType.objects.create(
        source_collection=collection, rag_type=BaseRagType.RagType.GRAPH
    )
    GraphRag.objects.create(base_rag_type=rag_type, llm=config)

    resp = client.post(
        "/api/llm-configs/bulk-delete/", {"ids": [config.id]}, format="json"
    )

    assert resp.status_code == 207, resp.data
    assert resp.data["skipped"] == [{"id": config.id, "reason": "in_use_restricted"}]
    usage = _preview_usage(client, config.id)
    assert usage["blocked"] is True
    agents_usage = by_type(usage, "agents")
    assert agents_usage["visible_count"] == 1
    assert agents_usage["visible_sample"] == [_ref("agents", agent.id, "r")]
    assert by_type(usage, "knowledge_sources")["visible_count"] == 0


@pytest.mark.django_db
def test_single_destroy_hidden_usage_blocked(django_user_model, org_a):
    client = custom_role_client(
        django_user_model,
        org_a,
        "deleter4@example.com",
        **{ResourceType.LLM_CONFIGS: Permission.DELETE},
    )
    config = _config(org_a, "c")
    AgentDefinition.objects.create(org=org_a, name="hidden", llm_config=config)

    resp = client.delete(f"/api/llm-configs/{config.id}/")

    assert resp.status_code == 403, resp.data
    assert resp.data["errors"][0]["code"] == "in_use_restricted"
    assert LLMConfig.objects.filter(id=config.id).exists()


# ---------------------------------------------------------------------------
# A config that fills an organization default is used by what runs on it
# ---------------------------------------------------------------------------


def _agent_on_the_default(org, name):
    agent = AgentDefinition.objects.create(org=org, name=name, use_default_llm_config=True)
    return "agents", agent.id, name


def _table_on_the_default(org, name):
    graph = _graph(org, name)
    ClassificationDecisionTableNode.objects.create(graph=graph, use_default_llm_config=True)
    return "flows", graph.id, name


def _assistant_on_the_default(org, name):
    graph = _graph(org, name)
    FlowAssistant.objects.create(graph=graph, llm_config=None)
    return "flows", graph.id, name


DEFAULT_USERS = {
    DefaultModelRole.AGENT: _agent_on_the_default,
    DefaultModelRole.CLASSIFICATION_DECISION_TABLE: _table_on_the_default,
    DefaultModelRole.FLOW_ASSISTANT: _assistant_on_the_default,
}


@pytest.mark.parametrize("role", DEFAULT_USERS, ids=str)
@pytest.mark.django_db
def test_deleting_a_default_lists_what_runs_on_it(django_user_model, org_a, org_b, role):
    client = org_admin_client(django_user_model, org_a, "admin@example.com")
    config = _config(org_a, "default")
    DefaultModels.objects.create(org=org_a, **{role: config})
    resource_type, entity_id, name = DEFAULT_USERS[role](org_a, "on default")
    # The same kind of user in another organization, on that organization's own default.
    DefaultModels.objects.create(org=org_b, **{role: _config(org_b, "b default")})
    DEFAULT_USERS[role](org_b, "foreign on default")

    usage = by_type(_preview_usage(client, config.id), resource_type)

    assert usage["visible_count"] == 1
    assert usage["visible_sample"] == [_ref(resource_type, entity_id, name)]


@pytest.mark.parametrize("role", DEFAULT_USERS, ids=str)
@pytest.mark.django_db
def test_deleting_a_config_that_fills_no_default_lists_no_default_user(
    django_user_model, org_a, role
):
    client = org_admin_client(django_user_model, org_a, "admin@example.com")
    config = _config(org_a, "not default")
    DefaultModels.objects.create(org=org_a, **{role: _config(org_a, "default")})
    DEFAULT_USERS[role](org_a, "on default")

    usage = _preview_usage(client, config.id)

    assert usage["blocked"] is False
    assert {bucket["visible_count"] for bucket in usage["by_resource_type"]} == {0}


@pytest.mark.django_db
def test_deleting_the_agent_default_is_refused_to_a_caller_who_cannot_see_its_agents(
    django_user_model, org_a
):
    client = custom_role_client(
        django_user_model,
        org_a,
        "deleter@example.com",
        **{ResourceType.LLM_CONFIGS: Permission.DELETE},
    )
    config = _config(org_a, "default")
    DefaultModels.objects.create(org=org_a, agent_llm_config=config)
    _agent_on_the_default(org_a, "hidden")

    resp = client.post("/api/llm-configs/bulk-delete/", {"ids": [config.id]}, format="json")

    assert resp.status_code == 207, resp.data
    assert resp.data["skipped"] == [{"id": config.id, "reason": "in_use_restricted"}]
    assert LLMConfig.objects.filter(id=config.id).exists()
