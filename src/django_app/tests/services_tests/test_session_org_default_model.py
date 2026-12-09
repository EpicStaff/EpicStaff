"""The LLM a session gives an agent or a Classification Decision Table on the org default.

An agent with `use_default_llm_config` runs on its organization's agent default, and a
Classification Decision Table node with it gives its LLM prompts without an own config
the organization's Classification Decision Table default. The default is read when the
session is built, so changing it changes the next session without saving the entity.
"""

import pytest

from agents.models import AgentDefinition
from ai_models.models import DefaultModels, LLMConfig, LLMModel, Provider
from tables.models import Edge, Graph, Session, StartNode
from tables.models.graph_models import (
    AgentNode,
    ClassificationDecisionTableNode,
    ClassificationDecisionTablePrompt,
    SubGraphNode,
)
from tables.services.session_manager_service import SessionManagerService
from tests.rbac_cross_org_fixtures import acme, beta  # noqa: F401

PROMPT_KEY = "triage"


def _config(org, model_name: str) -> LLMConfig:
    provider, _ = Provider.objects.get_or_create(name="openai")
    model = LLMModel.objects.create(name=model_name, llm_provider=provider)
    return LLMConfig.objects.create(custom_name=model_name, model=model, org=org)


def _flow(org, name: str, *, agent: AgentDefinition | None = None) -> Graph:
    """A flow whose Start leads to an agent node running `agent`."""
    graph = Graph.objects.create(name=name, org=org)
    start = StartNode.objects.create(graph=graph, variables={})
    agent_node = AgentNode.objects.create(graph=graph, node_name="writer", agent_definition=agent)
    Edge.objects.create(graph=graph, start_node_id=start.pk, end_node_id=agent_node.pk)
    return graph


def _classification_table(graph: Graph, **fields) -> ClassificationDecisionTableNode:
    node = ClassificationDecisionTableNode.objects.create(graph=graph, node_name="router", **fields)
    ClassificationDecisionTablePrompt.objects.create(
        cdt_node=node, prompt_key=PROMPT_KEY, prompt_text="Classify {text}"
    )
    return node


def _session_graph(graph: Graph):
    session = Session.objects.create(graph=graph, status=Session.SessionStatus.PENDING, variables={})
    return SessionManagerService().create_session_data(
        session, start_node=graph.start_node_list.first()
    ).graph


def _models_of(graph_data) -> tuple[str | None, str | None]:
    """The model the session's agent runs on, and the one its table's prompt runs on."""
    [agent_node] = graph_data.agent_node_list
    [table] = graph_data.classification_decision_table_node_list
    agent_llm = agent_node.agent_definition.llm
    prompt_llm = table.prompts[PROMPT_KEY].llm_data
    return (
        agent_llm.config.model if agent_llm else None,
        prompt_llm.config.model if prompt_llm else None,
    )


@pytest.mark.django_db
def test_entities_on_the_org_default_run_on_its_current_value(acme):
    defaults = DefaultModels.objects.create(
        org=acme,
        agent_llm_config=_config(acme, "agent-default-v1"),
        cdt_llm_config=_config(acme, "table-default-v1"),
    )
    graph = _flow(
        acme, "on-defaults", agent=AgentDefinition.objects.create(
            org=acme, name="writer", use_default_llm_config=True
        )
    )
    _classification_table(graph, use_default_llm_config=True)

    assert _models_of(_session_graph(graph)) == ("agent-default-v1", "table-default-v1")

    defaults.agent_llm_config = _config(acme, "agent-default-v2")
    defaults.cdt_llm_config = _config(acme, "table-default-v2")
    defaults.save()

    assert _models_of(_session_graph(graph)) == ("agent-default-v2", "table-default-v2")


@pytest.mark.django_db
def test_entities_with_their_own_config_keep_it_next_to_an_org_default(acme):
    DefaultModels.objects.create(
        org=acme,
        agent_llm_config=_config(acme, "agent-default"),
        cdt_llm_config=_config(acme, "table-default"),
    )
    graph = _flow(
        acme, "own-configs", agent=AgentDefinition.objects.create(
            org=acme, name="writer", llm_config=_config(acme, "agent-own")
        )
    )
    _classification_table(graph, default_llm_config=_config(acme, "table-own"))

    assert _models_of(_session_graph(graph)) == ("agent-own", "table-own")


@pytest.mark.parametrize(
    "defaults",
    [None, {"flow_assistant_llm_config": "assistant-default"}],
    ids=["no-defaults-row", "no-default-of-these-roles"],
)
@pytest.mark.django_db
def test_entities_on_a_missing_org_default_get_no_llm(acme, defaults):
    if defaults is not None:
        DefaultModels.objects.create(
            org=acme, **{role: _config(acme, name) for role, name in defaults.items()}
        )
    graph = _flow(
        acme, "missing-defaults", agent=AgentDefinition.objects.create(
            org=acme, name="writer", use_default_llm_config=True
        )
    )
    _classification_table(graph, use_default_llm_config=True)

    graph_data = _session_graph(graph)

    assert _models_of(graph_data) == (None, None)
    assert graph_data.agent_node_list[0].agent_definition.llm_config_id is None
    assert graph_data.classification_decision_table_node_list[0].prompts[PROMPT_KEY].llm_id is None


@pytest.mark.django_db
def test_an_agent_of_another_org_never_runs_on_the_flow_org_default(acme, beta):
    DefaultModels.objects.create(org=acme, agent_llm_config=_config(acme, "acme-default"))
    DefaultModels.objects.create(org=beta, agent_llm_config=_config(beta, "beta-default"))
    foreign_agent = AgentDefinition.objects.create(
        org=beta, name="foreign", use_default_llm_config=True
    )
    graph = _flow(acme, "foreign-agent", agent=foreign_agent)

    [agent_node] = _session_graph(graph).agent_node_list

    assert agent_node.agent_definition.llm is None


@pytest.mark.django_db
def test_a_subflow_of_another_org_runs_its_agent_on_its_own_org_default(acme, beta):
    DefaultModels.objects.create(org=acme, agent_llm_config=_config(acme, "acme-default"))
    DefaultModels.objects.create(org=beta, agent_llm_config=_config(beta, "beta-default"))
    subflow = _flow(
        beta, "beta-subflow", agent=AgentDefinition.objects.create(
            org=beta, name="inner", use_default_llm_config=True
        )
    )
    parent = Graph.objects.create(name="acme-parent", org=acme)
    start = StartNode.objects.create(graph=parent, variables={})
    subflow_node = SubGraphNode.objects.create(graph=parent, node_name="sub", subgraph=subflow)
    Edge.objects.create(graph=parent, start_node_id=start.pk, end_node_id=subflow_node.pk)
    session = Session.objects.create(graph=parent, status=Session.SessionStatus.PENDING, variables={})

    session_data = SessionManagerService().create_session_data(session, start_node=start)

    [subflow_data] = session_data.unique_subgraph_list
    [agent_node] = subflow_data.data.agent_node_list
    assert agent_node.agent_definition.llm.config.model == "beta-default"
