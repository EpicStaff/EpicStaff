from datetime import date

import pytest
from django.urls import reverse
from rest_framework import status

from agents.models import AgentDefinition
from ai_models.domain.specs import ModelKind
from tables.models import Session
from tables.models.graph_models import (
    AgentNode,
    ClassificationDecisionTableNode,
    ClassificationDecisionTablePrompt,
    Edge,
)
from tables.models.graph_models import StartNode
from tables.services.secrets import secret_service
from ai_models.models import (
    LLMConfig,
    LLMModel,
    OrganizationModelPolicy,
    Provider,
    DecisionConfig,
)
from tests.ai_models_tests.factories import make_model, patch_decision_models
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


# ---- a flow whose decision table asks a decision model config ----

JEV = {"provider": "typesafe", "model_name": "typesafe/jev-1.14.0"}
CLOUDFLARE = {"provider": "cloudflare", "model_name": "cloudflare/clef"}
KEY = object()
BINNED_KEY = object()
LLM_CONFIG = object()
# LiteLLM signs a request to this address with the server's own AWS credentials.
AWS_ADDRESS = "arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/decider"


@pytest.fixture
def run_decision_model_flow(
    auth_client, redis_client_mock, session_data, graph, default_org, llm_config
):
    """Factory -> the answer to starting a flow whose only node asks the config of `fields`."""

    def _run(**fields):
        def link(value):
            if value is LLM_CONFIG:
                return llm_config
            if value in (KEY, BINNED_KEY):
                secret = secret_service.create(text="decision-key", org=default_org, name="DECISION_KEY")
                if value is BINNED_KEY:
                    secret.delete()
                return secret
            return value

        config = DecisionConfig.objects.create(
            org=default_org,
            custom_name="decider",
            **{
                name: link(value) if name in ("api_key_secret", "llm_config") else value
                for name, value in fields.items()
            },
        )
        node = ClassificationDecisionTableNode.objects.create(graph=graph, node_name="table")
        ClassificationDecisionTablePrompt.objects.create(
            cdt_node=node,
            prompt_key="check",
            kind="decision",
            decision_config=config,
            questions={"is_engineering": {"type": "noul", "instructions": "Engineering?"}},
            input_map={"company": "variables.additionalProp1"},
            result_variable="check",
        )
        start_node = StartNode.objects.get(graph=graph)
        Edge.objects.create(graph=graph, start_node_id=start_node.id, end_node_id=node.id)
        return auth_client.post(reverse("run-session"), session_data, format="json")

    return _run


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("fields", "policy", "code"),
    [
        pytest.param(
            {**JEV, "api_key_secret": KEY},
            {"enabled_decision_models": []},
            "model_not_allowed",
            id="model-blocked",
        ),
        pytest.param(
            {"provider": "llm", "llm_config": LLM_CONFIG},
            {"decision_llm_allowed": False},
            "model_not_allowed",
            id="llm-forbidden",
        ),
        pytest.param(JEV, {"enabled_decision_models": []}, "model_not_allowed", id="blocked-without-a-key"),
        pytest.param(
            {"provider": "typesafe", "model_name": "typesafe/jev-0.1.0", "api_key_secret": KEY},
            {"enabled_decision_models": [{"provider": "typesafe", "model": "typesafe/jev-1.14.0"}]},
            "model_not_allowed",
            id="model-left-the-catalog-of-a-limited-organization",
        ),
        pytest.param({"provider": ""}, None, "config_needs_review", id="no-provider"),
        pytest.param(
            {"provider": "gone", "model_name": "gone/model", "api_key_secret": KEY},
            None,
            "config_needs_review",
            id="provider-left-the-catalog",
        ),
        pytest.param(
            {"provider": "typesafe", "api_key_secret": KEY}, None, "config_needs_review", id="no-model"
        ),
        pytest.param(JEV, None, "config_needs_review", id="no-key"),
        # Security control: without a key LiteLLM would use the server's own Azure identity.
        pytest.param(
            {
                "provider": "azure_ai",
                "model_name": "azure_ai/Microsoft-Decision-1",
                "connection": {"base_url": "https://acme.azure.example"},
            },
            None,
            "config_needs_review",
            id="no-key-for-azure",
        ),
        pytest.param(
            {**JEV, "api_key_secret": BINNED_KEY}, None, "config_needs_review", id="key-in-the-bin"
        ),
        pytest.param(
            {**CLOUDFLARE, "api_key_secret": KEY}, None, "config_needs_review", id="no-base-url"
        ),
        pytest.param(
            {
                "provider": "strands_decider",
                "model_name": "strands_decider/strands-decider-2B-hobson-v19",
                "connection": {"base_url": AWS_ADDRESS},
            },
            None,
            "config_needs_review",
            id="base-url-is-not-http",
        ),
        pytest.param({"provider": "llm"}, None, "config_needs_review", id="llm-config-deleted"),
    ],
)
def test_a_flow_whose_decision_config_cannot_work_does_not_start(
    run_decision_model_flow, redis_client_mock, graph, default_org, fields, policy, code
):
    if policy is not None:
        OrganizationModelPolicy.objects.create(org=default_org, **policy)

    response = run_decision_model_flow(**fields)

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert error_codes(response.data) == [code]
    assert "decider" in error_text(response.data)
    assert list(Session.objects.filter(graph=graph).values_list("status", flat=True)) == ["error"]
    redis_client_mock.publish.assert_not_called()


@pytest.mark.django_db
def test_the_refusal_names_only_what_stops_the_run(run_decision_model_flow):
    # A model that left the catalog is a reason to review, not one that stops the run.
    response = run_decision_model_flow(provider="cloudflare", model_name="cloudflare/retired")

    assert error_text(response.data) == (
        "Decision model config 'decider' cannot run: No provider key is selected; "
        "base_url: This field is required. Edit the config in Settings → AI Models and try again."
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("llm_link", "named"), [(LLM_CONFIG, "gpt-4o"), (None, "LLM")], ids=["linked", "not-linked"]
)
def test_a_forbidden_llm_option_names_the_linked_model(
    run_decision_model_flow, default_org, llm_link, named
):
    OrganizationModelPolicy.objects.create(org=default_org, decision_llm_allowed=False)

    response = run_decision_model_flow(provider="llm", llm_config=llm_link)

    assert error_codes(response.data) == ["model_not_allowed"]
    assert f"'{named}'" in error_text(response.data)


@pytest.mark.django_db
def test_a_linked_llm_config_refuses_the_run_as_it_does_on_an_agent(
    run_decision_model_flow, redis_client_mock, llm_config
):
    llm_config.parameters = {"temperature": 5}
    llm_config.save()

    response = run_decision_model_flow(provider="llm", llm_config=LLM_CONFIG)

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert error_codes(response.data) == ["config_needs_review"]
    assert llm_config.custom_name in error_text(response.data)
    redis_client_mock.publish.assert_not_called()


@pytest.mark.django_db
@pytest.mark.parametrize("deprecated", [True, False], ids=["deprecated", "left-the-catalog"])
def test_a_flow_on_an_outdated_decision_model_still_starts(
    monkeypatch, run_decision_model_flow, redis_client_mock, graph, deprecated
):
    model_name = "typesafe/jev-0.1.0"
    if deprecated:
        outdated = make_model(
            name=model_name,
            provider="typesafe",
            kind=ModelKind.DECISION,
            deprecation_date=date(2020, 1, 1),
        )
        patch_decision_models(monkeypatch, "typesafe", outdated)

    response = run_decision_model_flow(provider="typesafe", model_name=model_name, api_key_secret=KEY)

    assert response.status_code == status.HTTP_201_CREATED, response.content
    redis_client_mock.publish.assert_called()
    assert not Session.objects.filter(graph=graph, status="error").exists()
