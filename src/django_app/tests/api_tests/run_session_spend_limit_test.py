"""POST /api/run-session/ and /api/run-session/test/ refuse a flow that can spend on LLMs
while its organisation's spend limit is reached: a flow with an agent or task node, at any
subflow depth. A flow without such nodes still runs."""

from datetime import UTC, datetime
from unittest.mock import patch

import fakeredis
import pytest
from django.urls import reverse
from rest_framework import status

from agents.models import AgentDefinition
from tables.models import Graph, PythonCode, Session, WebhookTrigger
from tables.models.graph_models import AgentNode, Edge, PythonNode, StartNode, SubGraphNode, TaskNode
from tables.models.graph_models import WebhookTriggerNode
from tables.services.redis_service import RedisService
from tests.fixtures import *  # noqa: F401,F403

YEARLY_LIMIT = "100.00"


class _RedisWithCrewListening(fakeredis.FakeRedis):
    """Redis as Django sees it while a crew instance listens for new sessions."""

    def publish(self, channel, message, *args, **kwargs):
        super().publish(channel, message, *args, **kwargs)
        return 1


@pytest.fixture
def spend_redis():
    # RedisService's client: the ledger's limits and counters and the session publish.
    redis = _RedisWithCrewListening(server=fakeredis.FakeServer())
    with patch.object(RedisService(), "_redis_client", redis):
        yield redis


def _year_spent(redis, org, spent: str) -> None:
    # The ledger reads the current period from the clock, so the year is taken from it too.
    year = datetime.now(UTC).year
    redis.hset(f"org:{org.id}:spend:limits", mapping={"year": YEARLY_LIMIT})
    redis.set(f"org:{org.id}:spend:year:{year}", spent)


@pytest.fixture
def limit_reached(spend_redis, default_org):
    _year_spent(spend_redis, default_org, "150")


@pytest.fixture
def run_flow(auth_client, graph, session_data, default_org, org_storage):
    """Starts `graph` through the endpoint under test: a manual run, or a test run from a webhook trigger."""
    # Webhook-trigger and Python code always use storage, so a run of them mints a storage account.
    org_storage(default_org)

    def run(endpoint: str):
        if endpoint == "run-session":
            return auth_client.post(reverse("run-session"), session_data, format="json")
        trigger_node = WebhookTriggerNode.objects.create(
            graph=graph,
            node_name="Incoming order",
            webhook_trigger=WebhookTrigger.objects.create(path="spend-limit-path", org=default_org),
            python_code=PythonCode.objects.create(code="def main(trigger_payload, **kwargs): ..."),
        )
        return auth_client.post(
            reverse("run-session-test"),
            {
                "graph_id": graph.id,
                "node_type": "webhook-trigger",
                "node_id": trigger_node.id,
                "payload": {"order_id": 1},
            },
            format="json",
        )

    return run


ENDPOINTS = [pytest.param("run-session", id="run-session"), pytest.param("run-session-test", id="test-run")]


def _after_start(node) -> None:
    """Connects `node` to its flow's start node, so the flow is runnable but for the spend check."""
    start_node, _ = StartNode.objects.get_or_create(graph=node.graph, defaults={"variables": {}})
    Edge.objects.create(graph=node.graph, start_node_id=start_node.id, end_node_id=node.id)


def _add_agent_node(graph, llm_config) -> None:
    agent_definition = AgentDefinition.objects.create(
        org=graph.org, name="spender", llm_config=llm_config
    )
    _after_start(AgentNode.objects.create(graph=graph, node_name="agent-node", agent_definition=agent_definition))


def _add_python_node(graph) -> None:
    _after_start(
        PythonNode.objects.create(
            graph=graph, node_name="python-node", python_code=PythonCode.objects.create(code="def main(): ...")
        )
    )


def _subflow(graph, name: str, child: Graph | None = None) -> Graph:
    child = child or Graph.objects.create(name=name, org=graph.org)
    _after_start(SubGraphNode.objects.create(graph=graph, node_name=f"run-{name}", subgraph=child))
    return child


@pytest.mark.django_db
@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_flow_with_an_agent_node_is_refused_with_429_and_no_session(
    run_flow, graph, llm_config, limit_reached, endpoint
):
    _add_agent_node(graph, llm_config)

    response = run_flow(endpoint)

    assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS, response.content
    body = response.json()
    next_year = datetime.now(UTC).year + 1
    assert body["type"] == "client_error"
    [refusal] = body["errors"]
    assert (refusal["code"], refusal["attr"], refusal["context"]) == (
        "spend_limit_reached",
        None,
        {
            "period": "year",
            "limit_usd": YEARLY_LIMIT,
            "spent_usd": "150.000000",
            "resets_at": f"{next_year}-01-01T00:00:00Z",
        },
    )
    assert refusal["detail"]
    assert not Session.objects.filter(graph=graph).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_flow_with_a_task_node_two_subflows_deep_is_refused(run_flow, graph, limit_reached, endpoint):
    grandchild = _subflow(_subflow(graph, "child"), "grandchild")
    _after_start(TaskNode.objects.create(graph=grandchild, node_name="task-node", instructions="Summarise."))

    response = run_flow(endpoint)

    assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS, response.content
    assert not Session.objects.filter(graph=graph).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_flow_without_agent_or_task_nodes_still_runs_at_the_limit(run_flow, graph, limit_reached, endpoint):
    _add_python_node(graph)

    response = run_flow(endpoint)

    assert response.status_code == status.HTTP_201_CREATED, response.content
    assert Session.objects.filter(pk=response.json()["session_id"], graph=graph).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_flows_that_are_each_others_subflow_are_not_refused(run_flow, graph, limit_reached, endpoint):
    # The spend check walks the subflows once each; the run path then rejects the cycle itself.
    _subflow(_subflow(graph, "child"), "parent", child=graph)

    response = run_flow(endpoint)

    assert response.status_code != status.HTTP_429_TOO_MANY_REQUESTS, response.content
    # The run got past the spend check to the point where the session is created.
    assert Session.objects.filter(graph=graph).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_flow_with_an_agent_node_runs_under_the_limit(
    run_flow, graph, llm_config, spend_redis, default_org, endpoint
):
    _year_spent(spend_redis, default_org, "99.99")
    _add_agent_node(graph, llm_config)

    response = run_flow(endpoint)

    assert response.status_code == status.HTTP_201_CREATED, response.content
    assert Session.objects.filter(pk=response.json()["session_id"], graph=graph).exists()
