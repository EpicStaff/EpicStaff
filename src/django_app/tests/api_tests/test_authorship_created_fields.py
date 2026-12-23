"""Authored resources return `created_by` as a user summary and `created_at` as an ISO time,
also where they are nested in another resource; a copy is authored by the copier."""

from datetime import UTC, datetime

import pytest
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import status

from tables.models import (
    Graph,
    PythonCode,
    SubGraphNode,
    TelegramTriggerNode,
    WebhookTrigger,
    WebhookTriggerNode,
)
from realtime.models import (
    ElevenLabsRealtimeConfig,
    GeminiRealtimeConfig,
    OpenAIRealtimeConfig,
)
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tools.models import PythonCodeTool

OLD_CREATED_AT = datetime(2001, 1, 1, tzinfo=UTC)


def _summary(user) -> dict:
    return {"id": user.id, "display_name": user.display_name or None, "avatar_url": None}


def _parse(rendered: str) -> datetime:
    assert isinstance(rendered, str), rendered
    parsed = parse_datetime(rendered)
    assert parsed is not None, f"not an ISO datetime: {rendered!r}"
    return parsed


def _rows(body):
    return body["results"] if isinstance(body, dict) else body


def _python_code() -> PythonCode:
    return PythonCode.objects.create(code="def main(): return 1", entrypoint="main")


def _python_code_tool(org, *, name: str, author=None) -> PythonCodeTool:
    return PythonCodeTool.objects.create(
        name=name, description="tool", python_code=_python_code(), org=org, created_by=author
    )


@pytest.fixture
def acme_admin(admin_acme):
    admin_acme.display_name = "Acme Admin"
    admin_acme.save(update_fields=["display_name"])
    return admin_acme


@pytest.fixture
def acme_client(client_as, acme_admin, acme):
    client = client_as(acme_admin)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return client


@pytest.mark.django_db
def test_trigger_nodes_nest_the_trigger_author_and_creation_time(acme_client, acme_admin, acme):
    trigger = WebhookTrigger.objects.create(path="nested", org=acme, created_by=acme_admin)
    graph = Graph.objects.create(name="trigger-flow", org=acme)
    webhook_node = WebhookTriggerNode.objects.create(
        graph=graph, node_name="hook", python_code=_python_code(), webhook_trigger=trigger
    )
    telegram_node = TelegramTriggerNode.objects.create(
        graph=graph, node_name="telegram", webhook_trigger=trigger
    )

    webhook_detail = acme_client.get(f"/api/webhook-trigger-nodes/{webhook_node.id}/")
    telegram_detail = acme_client.get(f"/api/telegram-trigger-nodes/{telegram_node.id}/")

    for response in (webhook_detail, telegram_detail):
        assert response.status_code == status.HTTP_200_OK, response.data
        nested = response.json()["webhook_trigger"]
        assert nested["created_by"] == _summary(acme_admin)
        assert _parse(nested["created_at"]) == trigger.created_at


@pytest.mark.django_db
def test_flow_light_list_returns_the_author(acme_client, acme_admin, acme):
    graph = Graph.objects.create(name="light-flow", org=acme, created_by=acme_admin)

    response = acme_client.get("/api/graph-light/")

    assert response.status_code == status.HTTP_200_OK, response.data
    listed = next(row for row in _rows(response.json()) if row["id"] == graph.id)
    assert listed["created_by"] == _summary(acme_admin)
    assert _parse(listed["created_at"]) == graph.created_at


@pytest.mark.django_db
def test_subgraph_node_detail_returns_the_subflow_author(acme_client, member_only, acme):
    subflow = Graph.objects.create(name="subflow", org=acme, created_by=member_only)
    node = SubGraphNode.objects.create(
        graph=Graph.objects.create(name="parent-flow", org=acme),
        node_name="sub",
        subgraph=subflow,
    )

    response = acme_client.get(f"/api/subgraph-nodes/{node.id}/")

    assert response.status_code == status.HTTP_200_OK, response.data
    assert response.json()["subgraph_detail"]["created_by"] == _summary(member_only)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("model", "url", "make_source"),
    [
        (
            PythonCodeTool,
            "/api/python-code-tool/{}/copy/",
            lambda org, author: _python_code_tool(org, name="source-tool", author=author),
        ),
        (
            Graph,
            "/api/graphs/{}/copy/",
            lambda org, author: Graph.objects.create(name="source-flow", org=org, created_by=author),
        ),
    ],
    ids=["tool", "flow"],
)
def test_copy_is_authored_by_the_copier_with_a_fresh_creation_time(
    model, url, make_source, acme_client, acme_admin, member_only, acme
):
    source = make_source(acme, member_only)
    model.objects.filter(pk=source.pk).update(created_at=OLD_CREATED_AT)
    before = timezone.now()

    response = acme_client.post(url.format(source.id), {}, format="json")

    assert response.status_code == status.HTTP_201_CREATED, response.data
    assert response.json()["created_by"] == _summary(acme_admin)
    assert _parse(response.json()["created_at"]) >= before
    assert model.objects.get(pk=response.data["id"]).created_by_id == acme_admin.id


# ---- org scoping: routes not pinned by the org-scoping or authorship tests elsewhere ----


def _beta_graph(beta, name: str = "beta-flow") -> Graph:
    return Graph.objects.create(name=name, org=beta)


def _beta_config_url(route: str, model):
    def make_url(beta) -> str:
        return f"/api/{route}/{model.objects.create(org=beta, custom_name='beta-row').id}/"

    make_url.__name__ = route
    return make_url


def _beta_webhook_trigger_node_url(beta) -> str:
    node = WebhookTriggerNode.objects.create(
        graph=_beta_graph(beta),
        node_name="hook",
        python_code=_python_code(),
        webhook_trigger=WebhookTrigger.objects.create(path="beta-trigger", org=beta),
    )
    return f"/api/webhook-trigger-nodes/{node.id}/"


def _beta_graph_light_url(beta) -> str:
    return f"/api/graph-light/{_beta_graph(beta).id}/"


def _beta_subgraph_node_url(beta) -> str:
    node = SubGraphNode.objects.create(
        graph=_beta_graph(beta), node_name="sub", subgraph=_beta_graph(beta, "beta-subflow")
    )
    return f"/api/subgraph-nodes/{node.id}/"


OTHER_ORG_DETAIL_URLS = [
    _beta_config_url("openai-realtime-configs", OpenAIRealtimeConfig),
    _beta_config_url("elevenlabs-realtime-configs", ElevenLabsRealtimeConfig),
    _beta_config_url("gemini-realtime-configs", GeminiRealtimeConfig),
    _beta_webhook_trigger_node_url,
    _beta_graph_light_url,
    _beta_subgraph_node_url,
]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "beta_detail_url", OTHER_ORG_DETAIL_URLS, ids=lambda make_url: make_url.__name__
)
def test_other_org_authored_row_is_not_found(beta_detail_url, acme_client, beta):
    response = acme_client.get(beta_detail_url(beta))

    assert response.status_code == status.HTTP_404_NOT_FOUND
