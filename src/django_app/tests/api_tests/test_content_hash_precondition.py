import pytest
from django.urls import reverse
from rest_framework import status

from tables.models import AgentNode, StartNode
from tables.models.graph_models import WebhookTriggerNode
from tables.models.python_models import PythonCode
from tests.error_envelope import error_codes
from tests.fixtures import *


@pytest.fixture
def agent_node(graph):
    return AgentNode.objects.create(node_name="test_agent_node", graph=graph)


@pytest.fixture
def start_node(graph):
    return StartNode.objects.create(graph=graph, variables={})


@pytest.fixture
def webhook_node(graph):
    python_code = PythonCode.objects.create(
        code="def main(): return 1", entrypoint="main", global_kwargs={}
    )
    return WebhookTriggerNode.objects.create(
        node_name="webhook_node", graph=graph, python_code=python_code, webhook_trigger=None
    )


def _webhook_payload(node, python_code_hash=None):
    python_code = {
        "code": "def main(): return 99",
        "entrypoint": "main",
        "libraries": [],
        "global_kwargs": {},
    }
    if python_code_hash is not None:
        python_code["content_hash"] = python_code_hash
    return {
        "node_name": node.node_name,
        "graph": node.graph_id,
        "python_code": python_code,
        "webhook_trigger": None,
        "metadata": {},
    }


@pytest.mark.django_db
def test_first_save_wins_and_a_second_save_with_the_same_hash_is_refused(
    auth_client, agent_node
):
    original_hash = agent_node.content_hash
    url = reverse("agentnode-detail", args=[agent_node.id])

    first = auth_client.patch(
        url, {"node_name": "user_a_name", "content_hash": original_hash}, format="json"
    )
    second = auth_client.patch(
        url, {"node_name": "user_b_name", "content_hash": original_hash}, format="json"
    )

    assert first.status_code == status.HTTP_200_OK, first.content
    assert second.status_code == status.HTTP_409_CONFLICT, second.content
    assert error_codes(second.data) == ["content_hash_conflict"]
    agent_node.refresh_from_db()
    assert agent_node.node_name == "user_a_name"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "method, url_name, node_fixture, payload",
    [
        ("patch", "agentnode-detail", "agent_node", {"node_name": "changed"}),
        ("put", "agentnode-detail", "agent_node", {"node_name": "changed", "metadata": {}}),
        ("patch", "startnode-detail", "start_node", {"variables": {"key": "value"}}),
    ],
    ids=["agent-patch", "agent-put", "start-patch"],
)
def test_a_stale_hash_is_refused_and_nothing_is_saved(
    request, auth_client, method, url_name, node_fixture, payload
):
    node = request.getfixturevalue(node_fixture)
    hash_before = node.content_hash
    body = {**payload, "graph": node.graph_id, "content_hash": "stale_hash"}

    response = getattr(auth_client, method)(
        reverse(url_name, args=[node.id]), body, format="json"
    )

    assert response.status_code == status.HTTP_409_CONFLICT, response.content
    node.refresh_from_db()
    assert node.content_hash == hash_before


@pytest.mark.django_db
def test_a_save_without_a_hash_skips_the_check(auth_client, agent_node):
    response = auth_client.patch(
        reverse("agentnode-detail", args=[agent_node.id]),
        {"node_name": "updated_name"},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    agent_node.refresh_from_db()
    assert agent_node.node_name == "updated_name"


@pytest.mark.django_db
def test_a_stale_nested_python_code_hash_is_refused(auth_client, webhook_node):
    response = auth_client.put(
        reverse("webhooktriggernode-detail", args=[webhook_node.id]),
        _webhook_payload(webhook_node, python_code_hash="stale_python_code_hash"),
        format="json",
    )

    assert response.status_code == status.HTTP_409_CONFLICT, response.content
    webhook_node.python_code.refresh_from_db()
    assert webhook_node.python_code.code == "def main(): return 1"


@pytest.mark.django_db
def test_a_python_code_edit_with_the_current_hash_changes_the_node_hash(
    auth_client, webhook_node
):
    node_hash_before = webhook_node.content_hash

    response = auth_client.put(
        reverse("webhooktriggernode-detail", args=[webhook_node.id]),
        _webhook_payload(
            webhook_node, python_code_hash=webhook_node.python_code.content_hash
        ),
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    webhook_node.refresh_from_db()
    webhook_node.python_code.refresh_from_db()
    assert webhook_node.python_code.code == "def main(): return 99"
    assert webhook_node.content_hash != node_hash_before
