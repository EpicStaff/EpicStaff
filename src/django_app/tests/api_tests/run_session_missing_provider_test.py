import pytest
from django.urls import reverse
from rest_framework import status

from agents.models import AgentDefinition
from tables.models import Session
from tables.models.graph_models import AgentNode, Edge
from tables.models.graph_models import StartNode
from ai_models.models import LLMConfig, LLMModel, Provider
from tests.error_envelope import error_codes, error_text
from tests.fixtures import *


@pytest.mark.django_db
def test_run_session_with_deleted_llm_provider_returns_400_naming_the_config(
    auth_client, redis_client_mock, session_data, graph, default_org
):
    provider = Provider.objects.create(name="doomed-provider")
    model = LLMModel.objects.create(name="llm", org=default_org, llm_provider=provider)
    llm_config = LLMConfig.objects.create(
        custom_name="Agent main LLM", model=model, org=default_org
    )
    agent_definition = AgentDefinition.objects.create(
        org=default_org, name="doomed-agent", llm_config=llm_config
    )
    agent_node = AgentNode.objects.create(
        graph=graph, node_name="agent-node", agent_definition=agent_definition
    )
    start_node = StartNode.objects.get(graph=graph)
    Edge.objects.create(graph=graph, start_node_id=start_node.id, end_node_id=agent_node.id)
    provider.delete()

    response = auth_client.post(reverse("run-session"), session_data, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert error_codes(response.data) == ["config_provider_missing"]
    assert "Agent main LLM" in error_text(response.data)
    assert not Session.objects.filter(graph=graph, status="running").exists()


@pytest.mark.django_db
def test_run_session_with_a_setting_the_model_does_not_accept_returns_400_naming_the_config(
    auth_client, redis_client_mock, session_data, graph, default_org, llm_config
):
    # The committed catalog caps gpt-4o's temperature at 2.
    llm_config.parameters = {"temperature": 5}
    llm_config.save()
    agent_definition = AgentDefinition.objects.create(
        org=default_org, name="stale-agent", llm_config=llm_config
    )
    agent_node = AgentNode.objects.create(
        graph=graph, node_name="agent-node", agent_definition=agent_definition
    )
    start_node = StartNode.objects.get(graph=graph)
    Edge.objects.create(graph=graph, start_node_id=start_node.id, end_node_id=agent_node.id)

    response = auth_client.post(reverse("run-session"), session_data, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert error_codes(response.data) == ["config_needs_review"]
    assert llm_config.custom_name in error_text(response.data)
    assert "temperature" in error_text(response.data)
    assert not Session.objects.filter(graph=graph, status="running").exists()
    redis_client_mock.publish.assert_not_called()


@pytest.mark.django_db
def test_run_session_with_a_model_the_organization_does_not_allow_returns_400_naming_the_config(
    auth_client, redis_client_mock, session_data, graph, default_org, llm_config
):
    from ai_models.models import OrganizationModelPolicy

    OrganizationModelPolicy.objects.create(org=llm_config.org, enabled_llm_models=[])
    agent_definition = AgentDefinition.objects.create(
        org=default_org, name="blocked-agent", llm_config=llm_config
    )
    agent_node = AgentNode.objects.create(
        graph=graph, node_name="agent-node", agent_definition=agent_definition
    )
    start_node = StartNode.objects.get(graph=graph)
    Edge.objects.create(graph=graph, start_node_id=start_node.id, end_node_id=agent_node.id)

    response = auth_client.post(reverse("run-session"), session_data, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert error_codes(response.data) == ["model_not_allowed"]
    assert error_text(response.data) == (
        f"LLM config '{llm_config.custom_name}' uses model 'gpt-4o'. Model is not allowed in "
        "this organization. Choose another model in Settings → AI Models and try again."
    )
    assert not Session.objects.filter(graph=graph, status="running").exists()
    redis_client_mock.publish.assert_not_called()
