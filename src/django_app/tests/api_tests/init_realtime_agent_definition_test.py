"""
API tests for initializing a realtime session from a RealtimeAgentDefinition
(the AgentDefinition-based counterpart to the legacy RealtimeAgent flow).

Covers:
- Happy path: agent_definition_id -> 201 + connection_key, redis publish with
  role/goal/backstory/memory mapped from the AgentDefinition.
- Surface resolution: default surface (place=ALL/REALTIME) tools + naive
  knowledge reach the published payload.
- Place filtering: place=CHAT-only surfaces are excluded; owned surfaces with
  no explicit AgentDefaultSurface row are included (implicit ALL).
- Graph-rag tie-break: basic search config wins over local when both are set.
- Knowledge is searched only through a RAG with a usable index, whatever its status.
- Refusals: another org's definition answers like an unknown id (400); an
  LLM config the model does not accept -> 400, nothing published; a storage tool in an
  org without its storage credential -> 500 org_storage_credential_missing; the voice
  agent's organisation at its spend limit -> 429, nothing published.
"""

import json
import re
from datetime import UTC, datetime
from unittest.mock import patch

import fakeredis
import pytest
from django.urls import reverse
from rest_framework import status

from agents.models import AgentDefaultSurface, AgentDefinition, Surface, SurfacePlace
from rbac.models import Organization
from agents.models.surface_models import (
    SurfaceGraphBasicSearchConfig,
    SurfaceGraphLocalSearchConfig,
    SurfaceKnowledge,
    SurfaceNaiveSearchConfig,
    SurfacePythonTool,
    SurfaceStorageItem,
    ToolMode,
)
from tables.models.graph_models import StorageFile
from tables.models.knowledge_models.collection_models import (
    BaseRagType,
    SourceCollection,
)
from tables.models.knowledge_models.graphrag_models import GraphRag
from tables.models.knowledge_models.naive_rag_models import NaiveRag
from tables.models.python_models import PythonCode, PythonCodeTool
from tables.models.realtime_models import OpenAIRealtimeConfig, RealtimeAgentDefinition
from tables.services.redis_service import RedisService
from tests.error_envelope import error_codes, error_text
from tests.fixtures import *  # noqa: F401,F403
from tests.knowledge_index import index_graph_rag, index_naive_rag


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def org_b(db):
    return Organization.objects.create(name="Org B")


@pytest.fixture
def agent_definition(default_org, llm_config):
    return AgentDefinition.objects.create(
        org=default_org,
        name="voice-agent",
        description="Helps with voice tasks",
        instruction_list=[{"name": "Instruction_1.md", "content": "Be concise and helpful"}],
        llm_config=llm_config,
    )


@pytest.fixture
def rt_agent_definition(agent_definition, openai_realtime_provider_config):
    return RealtimeAgentDefinition.objects.create(
        agent_definition=agent_definition,
        openai_config=openai_realtime_provider_config,
    )


@pytest.fixture
def py_tool_a(db):
    code = PythonCode.objects.create(code="def main(): pass")
    return PythonCodeTool.objects.create(
        name="voice-py-tool-a", description="test", python_code=code
    )


@pytest.fixture
def py_tool_b(db):
    code = PythonCode.objects.create(code="def main(): pass")
    return PythonCodeTool.objects.create(
        name="voice-py-tool-b", description="test", python_code=code
    )


@pytest.fixture
def naive_collection(default_org):
    collection = SourceCollection.objects.create(
        collection_name="voice-naive-coll", org=default_org
    )
    BaseRagType.objects.create(
        rag_type=BaseRagType.RagType.NAIVE, source_collection=collection
    )
    return collection


@pytest.fixture
def completed_naive_rag(naive_collection):
    base_rag_type = BaseRagType.objects.get(source_collection=naive_collection)
    naive_rag = NaiveRag.objects.create(
        base_rag_type=base_rag_type,
        rag_status=NaiveRag.NaiveRagStatus.COMPLETED,
    )
    index_naive_rag(naive_rag)
    return naive_rag


@pytest.fixture
def graph_collection(default_org):
    collection = SourceCollection.objects.create(
        collection_name="voice-graph-coll", org=default_org
    )
    BaseRagType.objects.create(
        rag_type=BaseRagType.RagType.GRAPH, source_collection=collection
    )
    return collection


@pytest.fixture
def completed_graph_rag(graph_collection):
    base_rag_type = BaseRagType.objects.get(source_collection=graph_collection)
    return index_graph_rag(
        GraphRag.objects.create(
            base_rag_type=base_rag_type,
            rag_status=GraphRag.GraphRagStatus.COMPLETED,
        )
    )


def _published_payload(redis_client_mock) -> dict:
    channel, body = redis_client_mock.publish.call_args[0]
    assert channel == "realtime_agents:schema"
    return json.loads(body)


# ---------------------------------------------------------------------------
# 1. Happy path
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_init_realtime_agent_definition_publishes_the_agent_schema(
    rt_agent_definition, auth_client, regular_user, redis_client_mock
):
    """A browser session publishes the definition's role/goal/backstory and the
    signed-in user's id, so the realtime service can attribute the session."""
    response = auth_client.post(
        reverse("init-realtime"),
        data={"agent_definition_id": rt_agent_definition.pk},
        format="json",
    )

    assert response.status_code == status.HTTP_201_CREATED, response.json()
    assert response.json()["connection_key"]
    payload = _published_payload(redis_client_mock)
    assert payload["role"] == "voice-agent"
    assert payload["goal"] == "Helps with voice tasks"
    assert payload["backstory"] == "Be concise and helpful"
    assert payload["memory"] is False
    assert payload["user_id"] == regular_user.id


# ---------------------------------------------------------------------------
# 2. Surface resolution through the API
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_init_realtime_agent_definition_resolves_surface_tools_and_knowledge(
    rt_agent_definition,
    auth_client,
    redis_client_mock,
    py_tool_a,
    naive_collection,
    completed_naive_rag,
):
    agent_definition = rt_agent_definition.agent_definition
    surface = Surface.objects.create(
        org=agent_definition.org, name="voice-surface"
    )
    SurfacePythonTool.objects.create(
        surface=surface, python_tool=py_tool_a, mode=ToolMode.ALLOW
    )
    knowledge = SurfaceKnowledge.objects.create(
        surface=surface, collection=naive_collection
    )
    SurfaceNaiveSearchConfig.objects.create(
        surface_knowledge=knowledge, search_limit=5, similarity_threshold="0.35"
    )
    AgentDefaultSurface.objects.create(
        agent_definition=agent_definition, surface=surface, place=SurfacePlace.REALTIME
    )

    url = reverse("init-realtime")
    response = auth_client.post(
        url, data={"agent_definition_id": rt_agent_definition.pk}, format="json"
    )

    assert response.status_code == status.HTTP_201_CREATED, response.json()

    payload = _published_payload(redis_client_mock)
    tool_names = {tool["unique_name"] for tool in payload["tools"]}
    assert f"python-code-tool:{py_tool_a.pk}" in tool_names

    assert payload["knowledge_collection_id"] == naive_collection.pk
    assert payload["rag_type_id"] == f"naive:{completed_naive_rag.naive_rag_id}"
    assert payload["rag_search_config"] is not None
    assert payload["rag_search_config"]["rag_type"] == "naive"


# ---------------------------------------------------------------------------
# 3. Place filtering
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_init_realtime_agent_definition_place_filtering(
    rt_agent_definition, auth_client, redis_client_mock, py_tool_a, py_tool_b
):
    agent_definition = rt_agent_definition.agent_definition

    chat_only_surface = Surface.objects.create(
        org=agent_definition.org, name="chat-only-surface"
    )
    SurfacePythonTool.objects.create(
        surface=chat_only_surface, python_tool=py_tool_a, mode=ToolMode.ALLOW
    )
    AgentDefaultSurface.objects.create(
        agent_definition=agent_definition,
        surface=chat_only_surface,
        place=SurfacePlace.CHAT,
    )

    owned_surface_implicit_all = Surface.objects.create(
        org=agent_definition.org,
        name="owned-implicit-all-surface",
        owner_agent=agent_definition,
    )
    SurfacePythonTool.objects.create(
        surface=owned_surface_implicit_all, python_tool=py_tool_b, mode=ToolMode.ALLOW
    )

    url = reverse("init-realtime")
    response = auth_client.post(
        url, data={"agent_definition_id": rt_agent_definition.pk}, format="json"
    )

    assert response.status_code == status.HTTP_201_CREATED, response.json()

    payload = _published_payload(redis_client_mock)
    tool_names = {tool["unique_name"] for tool in payload["tools"]}
    assert f"python-code-tool:{py_tool_a.pk}" not in tool_names
    assert f"python-code-tool:{py_tool_b.pk}" in tool_names


# ---------------------------------------------------------------------------
# 4. Graph-rag tie-break: basic wins over local
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_init_realtime_agent_definition_graph_rag_basic_wins_over_local(
    rt_agent_definition,
    auth_client,
    redis_client_mock,
    graph_collection,
    completed_graph_rag,
):
    agent_definition = rt_agent_definition.agent_definition
    surface = Surface.objects.create(
        org=agent_definition.org, name="graph-tie-break-surface"
    )
    knowledge = SurfaceKnowledge.objects.create(
        surface=surface, collection=graph_collection
    )
    SurfaceGraphBasicSearchConfig.objects.create(
        surface_knowledge=knowledge, k=15, max_context_tokens=8000
    )
    SurfaceGraphLocalSearchConfig.objects.create(
        surface_knowledge=knowledge, top_k_entities=20, top_k_relationships=20
    )
    AgentDefaultSurface.objects.create(
        agent_definition=agent_definition, surface=surface, place=SurfacePlace.ALL
    )

    url = reverse("init-realtime")
    response = auth_client.post(
        url, data={"agent_definition_id": rt_agent_definition.pk}, format="json"
    )

    assert response.status_code == status.HTTP_201_CREATED, response.json()

    payload = _published_payload(redis_client_mock)
    assert payload["rag_type_id"] == f"graph:{completed_graph_rag.graph_rag_id}"
    search_params = payload["rag_search_config"]["search_params"]
    assert search_params["search_method"] == "basic"
    assert search_params["k"] == 15


# ---------------------------------------------------------------------------
# 4b. A voice agent searches a RAG only through a usable index, whatever its status
# ---------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("rag_type", "rag_status", "indexed", "is_searched"),
    [
        # An outdated, partly failed or failed re-index keeps an index the agent searches.
        ("naive", "outdated", True, True),
        ("naive", "partial", True, True),
        ("naive", "failed", True, True),
        ("graph", "outdated", True, True),
        ("graph", "failed", True, True),
        # Nothing indexed: left out, completed or not.
        ("naive", "completed", False, False),
        ("graph", "completed", False, False),
    ],
)
def test_init_realtime_searches_a_collection_only_through_an_indexed_rag(
    rt_agent_definition,
    auth_client,
    redis_client_mock,
    naive_collection,
    graph_collection,
    rag_type,
    rag_status,
    indexed,
    is_searched,
):
    collection = naive_collection if rag_type == "naive" else graph_collection
    base_rag_type = BaseRagType.objects.get(source_collection=collection)
    if rag_type == "naive":
        rag = NaiveRag.objects.create(base_rag_type=base_rag_type, rag_status=rag_status)
        if indexed:
            index_naive_rag(rag)
    else:
        rag = GraphRag.objects.create(base_rag_type=base_rag_type, rag_status=rag_status)
        if indexed:
            index_graph_rag(rag)
    agent_definition = rt_agent_definition.agent_definition
    surface = Surface.objects.create(org=agent_definition.org, name="voice-index-surface")
    knowledge = SurfaceKnowledge.objects.create(surface=surface, collection=collection)
    if rag_type == "naive":
        SurfaceNaiveSearchConfig.objects.create(surface_knowledge=knowledge)
    else:
        SurfaceGraphBasicSearchConfig.objects.create(surface_knowledge=knowledge)
    AgentDefaultSurface.objects.create(
        agent_definition=agent_definition, surface=surface, place=SurfacePlace.REALTIME
    )

    response = auth_client.post(
        reverse("init-realtime"),
        data={"agent_definition_id": rt_agent_definition.pk},
        format="json",
    )

    assert response.status_code == status.HTTP_201_CREATED, response.json()
    payload = _published_payload(redis_client_mock)
    assert payload["rag_type_id"] == (f"{rag_type}:{rag.pk}" if is_searched else None)


# ---------------------------------------------------------------------------
# 5. Validation
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_init_realtime_refuses_another_orgs_definition_like_an_unknown_one(
    auth_client, org_b, redis_client_mock
):
    """Another org's id gets the same answer as an unknown id, so a guessed pk
    reveals nothing (both are refused as a nonexistent `agent_definition_id`)."""
    other_rt_agent_definition = RealtimeAgentDefinition.objects.create(
        agent_definition=AgentDefinition.objects.create(org=org_b, name="other-org-agent"),
        openai_config=OpenAIRealtimeConfig.objects.create(custom_name="other-org-openai-config", org=org_b),
    )
    url = reverse("init-realtime")
    unknown = auth_client.post(url, data={"agent_definition_id": 999999}, format="json")

    response = auth_client.post(
        url, data={"agent_definition_id": other_rt_agent_definition.pk}, format="json"
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert re.sub(r"\d", "", response.content.decode()) == re.sub(r"\d", "", unknown.content.decode())
    redis_client_mock.publish.assert_not_called()


@pytest.mark.django_db
@pytest.mark.parametrize("with_realtime_part", [False, True], ids=["no-realtime-part", "no-provider-config"])
def test_init_realtime_refuses_an_agent_without_a_usable_realtime_config(
    agent_definition, auth_client, redis_client_mock, with_realtime_part
):
    if with_realtime_part:
        RealtimeAgentDefinition.objects.create(agent_definition=agent_definition)

    response = auth_client.post(
        reverse("init-realtime"), data={"agent_definition_id": agent_definition.pk}, format="json"
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert error_codes(response.json()) == ["realtime_agent_not_configured"]
    assert [item["attr"] for item in response.json()["errors"]] == ["agent_definition_id"]


@pytest.mark.django_db
def test_init_realtime_refuses_an_llm_config_whose_settings_the_model_does_not_accept(
    rt_agent_definition, auth_client, redis_client_mock, llm_config
):
    # The committed catalog caps gpt-4o's temperature at 2.
    llm_config.parameters = {"temperature": 5}
    llm_config.save()

    response = auth_client.post(
        reverse("init-realtime"), data={"agent_definition_id": rt_agent_definition.pk}, format="json"
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert error_codes(response.json()) == ["config_needs_review"]
    message = error_text(response.json())
    assert llm_config.custom_name in message
    assert "temperature" in message
    redis_client_mock.publish.assert_not_called()


@pytest.mark.django_db
def test_init_realtime_without_the_orgs_storage_credential_gets_the_missing_credential_code(
    rt_agent_definition, auth_client, redis_client_mock
):
    agent_definition = rt_agent_definition.agent_definition
    surface = Surface.objects.create(org=agent_definition.org, name="storage-surface")
    storage_tool = PythonCodeTool.objects.create(
        name="voice-storage-tool",
        description="test",
        python_code=PythonCode.objects.create(code="def main(): pass"),
        use_storage=True,
    )
    SurfacePythonTool.objects.create(surface=surface, python_tool=storage_tool, mode=ToolMode.ALLOW)
    report = StorageFile.objects.create(
        org=agent_definition.org, name="report.txt", path="reports/report.txt"
    )
    SurfaceStorageItem.objects.create(surface=surface, storage_file=report, can_view="allow")
    AgentDefaultSurface.objects.create(
        agent_definition=agent_definition, surface=surface, place=SurfacePlace.REALTIME
    )

    response = auth_client.post(
        reverse("init-realtime"), data={"agent_definition_id": rt_agent_definition.pk}, format="json"
    )

    assert response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR, response.content
    assert error_codes(response.json()) == ["org_storage_credential_missing"]
    redis_client_mock.publish.assert_not_called()


# ---------------------------------------------------------------------------
# 6. Spend limit
# ---------------------------------------------------------------------------


class _RecordingRedis(fakeredis.FakeRedis):
    """RedisService's client over a fake server, keeping the channels it publishes to."""

    def __init__(self):
        super().__init__(server=fakeredis.FakeServer())
        self.published = []

    def publish(self, channel, message, *args, **kwargs):
        self.published.append(channel)
        return super().publish(channel, message, *args, **kwargs)


@pytest.mark.django_db
def test_init_realtime_is_refused_with_429_at_the_voice_agents_spend_limit(
    rt_agent_definition, auth_client
):
    redis = _RecordingRedis()
    org_id = rt_agent_definition.agent_definition.org_id
    year = datetime.now(UTC).year
    redis.hset(f"org:{org_id}:spend:limits", mapping={"year": "100.00"})
    redis.set(f"org:{org_id}:spend:year:{year}", "150")

    with patch.object(RedisService(), "_redis_client", redis):
        response = auth_client.post(
            reverse("init-realtime"),
            data={"agent_definition_id": rt_agent_definition.pk},
            format="json",
        )

    assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS, response.content
    body = response.json()
    assert body["type"] == "client_error"
    [refusal] = body["errors"]
    assert (refusal["code"], refusal["attr"], refusal["context"]) == (
        "spend_limit_reached",
        None,
        {
            "period": "year",
            "limit_usd": "100.00",
            "spent_usd": "150.000000",
            "resets_at": f"{year + 1}-01-01T00:00:00Z",
        },
    )
    assert refusal["detail"]
    # No realtime session was handed to the realtime service.
    assert redis.published == []
