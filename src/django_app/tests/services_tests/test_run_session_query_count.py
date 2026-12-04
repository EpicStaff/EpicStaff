"""Query budget for building and publishing one session.

`run_session` sits on the session-start path, so every query it repeats adds
latency before the flow begins. The graph below is representative: a start
node with its edge, two Python nodes declaring a secret (one with storage)
and a subgraph node whose subgraph has its own start node.
"""

import itertools

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from agents.models import AgentDefinition
from ai_models.models import DefaultModels, LLMConfig, LLMModel, Provider
from rbac.models import Organization
from storage_credentials.services.org_credential_store import org_credential_store
from storage_credentials.services.session_credential_service import session_credential_service
from tables.models import Graph, PythonCode, Session
from tables.models.graph_models import (
    AgentNode,
    ClassificationDecisionTableNode,
    ClassificationDecisionTablePrompt,
    Edge,
    PythonNode,
    StartNode,
    SubGraphNode,
    WebhookTriggerNode,
)
from tables.services.secrets import secret_service
from tables.services.session_manager_service import SessionManagerService
from tables.services.trigger_spec import TriggerSpec

SECRET_NAME = "query-count-key"

# Exact budget for representative_graph. If a change raises it, find the new
# query; if it lowers it, update the number. It includes run admission, asked
# before anything is written and again just before the publish: two queries each
# (the organization is active, and no plugin grant of it is inactive). It also includes the
# savepoint (SAVEPOINT, RELEASE) the warnings are saved in after the publish. Nothing in
# it uses the organization default model, so its defaults are never read.
RUN_SESSION_QUERY_COUNT = 70


def _python_node(graph: Graph, node_name: str, secret=None) -> PythonNode:
    if secret is None:
        code = "def main(**kwargs):\n    return 1\n"
    else:
        code = f'def main(**kwargs):\n    return get_secret("{SECRET_NAME}") is not None\n'
    python_code = PythonCode.objects.create(code=code, entrypoint="main")
    if secret is not None:
        python_code.secrets.set([secret])
    return PythonNode.objects.create(graph=graph, python_code=python_code, node_name=node_name)


def _webhook_trigger_node(graph: Graph, node_name: str) -> WebhookTriggerNode:
    python_code = PythonCode.objects.create(code="def main(**kwargs):\n    return 1\n", entrypoint="main")
    return WebhookTriggerNode.objects.create(graph=graph, python_code=python_code, node_name=node_name)


@pytest.fixture
def org(db, monkeypatch):
    org = Organization.objects.create(name="Org RunSessionQueryCount")
    # The storage-using node makes run_session issue session credentials. Only the
    # storage backend call is faked; the credential lookup and the account row it
    # persists stay real, so their queries count toward the budget.
    org_credential_store.save(org=org, access_key="org-access", secret_key="org-secret")

    # Access keys are unique per stored account, so a test running twice needs a
    # fresh key each time.
    account_numbers = itertools.count()

    async def mint_temporary_service_account(org_creds, policy, expiration):
        return f"temporary-access-{next(account_numbers)}", "temporary-secret"

    monkeypatch.setattr(
        session_credential_service,
        "_mint_temporary_service_account",
        mint_temporary_service_account,
    )
    return org


@pytest.fixture
def secret(org):
    return secret_service.create(text="value", org=org, name=SECRET_NAME)


@pytest.fixture
def subgraph(org):
    subgraph = Graph.objects.create(name="query-count-subgraph", org=org)
    subgraph_start = StartNode.objects.create(graph=subgraph, variables={"inner": 1})
    subgraph_python = _python_node(subgraph, "inner_python")
    Edge.objects.create(
        graph=subgraph, start_node_id=subgraph_start.pk, end_node_id=subgraph_python.pk
    )
    return subgraph


@pytest.fixture
def representative_graph(org, secret, subgraph):
    graph = Graph.objects.create(
        name="query-count-graph", org=org, metadata={"nodes": [{"canvas": "x" * 1000}]}
    )
    start = StartNode.objects.create(graph=graph, variables={"variables": {}})
    first_python = _python_node(graph, "first_python", secret=secret)
    second_python = _python_node(graph, "second_python", secret=secret)
    subgraph_node = SubGraphNode.objects.create(
        graph=graph, subgraph=subgraph, node_name="nested_flow"
    )
    Edge.objects.create(graph=graph, start_node_id=start.pk, end_node_id=first_python.pk)
    Edge.objects.create(graph=graph, start_node_id=first_python.pk, end_node_id=second_python.pk)
    Edge.objects.create(graph=graph, start_node_id=second_python.pk, end_node_id=subgraph_node.pk)
    return graph


@pytest.fixture
def published(monkeypatch):
    published = []
    # Crew is the only subscriber; the Redis round-trip is not under test.
    monkeypatch.setattr(
        SessionManagerService().redis_service,
        "publish_session_data",
        lambda *, session_data, org_id, storage_credentials=None, storage_credentials_by_grant=None: (
            published.append((session_data, org_id)) or 1
        ),
    )
    return published


def _run(graph: Graph) -> int:
    return SessionManagerService().run_session(
        graph_id=graph.pk, variables={}, trigger=TriggerSpec.manual()
    )


@pytest.mark.django_db
def test_run_session_stays_within_query_budget(
    representative_graph, published, django_assert_num_queries
):
    with django_assert_num_queries(RUN_SESSION_QUERY_COUNT):
        _run(representative_graph)

    assert len(published) == 1


@pytest.mark.django_db
def test_another_secret_declaring_python_node_adds_no_queries(
    representative_graph, secret, published, django_assert_num_queries
):
    _python_node(representative_graph, "third_python", secret=secret)

    with django_assert_num_queries(RUN_SESSION_QUERY_COUNT):
        _run(representative_graph)


@pytest.mark.django_db
def test_payload_carries_org_and_secrets_read_from_the_graph_rows(
    representative_graph, subgraph, published
):
    session_id = _run(representative_graph)

    [(session_data, published_org_id)] = published
    org_id = representative_graph.org_id
    assert published_org_id == org_id
    assert session_data.org_id == org_id

    python_nodes = {
        node.node_name.split(" #")[0]: node.python_code
        for node in session_data.graph.python_node_list
    }
    assert python_nodes.keys() == {"first_python", "second_python"}
    for python_code in python_nodes.values():
        assert python_code.org_id == org_id
        assert python_code.secret_names == [SECRET_NAME]
    for python_code in python_nodes.values():
        assert python_code.storage_org_prefix == f"org_{org_id}"
        assert python_code.storage_allowed_paths == [f"sessions/{session_id}/"]

    [subgraph_data] = session_data.unique_subgraph_list
    assert subgraph_data.id == subgraph.pk
    assert subgraph_data.initial_state == {"inner": 1}
    [inner_python] = subgraph_data.data.python_node_list
    assert inner_python.python_code.org_id == subgraph.org_id
    assert inner_python.python_code.secret_names == []

    assert Session.objects.get(pk=session_id).status == Session.SessionStatus.PENDING


@pytest.mark.django_db
def test_another_webhook_trigger_node_adds_no_queries(
    representative_graph, published, django_assert_num_queries
):
    _webhook_trigger_node(representative_graph, "first_webhook")
    with CaptureQueriesContext(connection) as one_webhook_trigger_node:
        _run(representative_graph)

    _webhook_trigger_node(representative_graph, "second_webhook")

    with django_assert_num_queries(len(one_webhook_trigger_node.captured_queries)):
        _run(representative_graph)

    [_, (session_data, _)] = published
    assert {
        node.python_code.org_id for node in session_data.graph.webhook_trigger_node_data_list
    } == {representative_graph.org_id}


def _add_model_users(graph: Graph, subgraph: Graph, config: LLMConfig) -> list:
    """An agent node and a Classification Decision Table in the flow, and an agent node in
    its subflow (same organization), all on `config`. Returns the rows that choose it."""
    org = graph.org
    flow_agent = AgentDefinition.objects.create(org=org, name="flow agent", llm_config=config)
    subflow_agent = AgentDefinition.objects.create(org=org, name="subflow agent", llm_config=config)
    AgentNode.objects.create(graph=graph, node_name="flow_agent", agent_definition=flow_agent)
    AgentNode.objects.create(graph=subgraph, node_name="subflow_agent", agent_definition=subflow_agent)
    table = ClassificationDecisionTableNode.objects.create(
        graph=graph, node_name="router", default_llm_config=config
    )
    ClassificationDecisionTablePrompt.objects.create(
        cdt_node=table, prompt_key="triage", prompt_text="Classify {text}"
    )
    return [flow_agent, subflow_agent, table]


def _switch_to_the_org_default(rows) -> None:
    for row in rows:
        setattr(row, row.default_model_config_field, None)
        row.use_default_llm_config = True
        row.save()


def _default_models_queries(captured: CaptureQueriesContext) -> list[str]:
    table = DefaultModels._meta.db_table
    return [query["sql"] for query in captured.captured_queries if f'"{table}"' in query["sql"]]


@pytest.mark.django_db
def test_the_org_defaults_are_read_once_and_only_when_something_runs_on_them(
    representative_graph, subgraph, published
):
    org = representative_graph.org
    provider, _ = Provider.objects.get_or_create(name="openai")
    config = LLMConfig.objects.create(
        org=org,
        custom_name="query-count-llm",
        model=LLMModel.objects.create(name="query-count-model", llm_provider=provider),
    )
    DefaultModels.objects.create(org=org, agent_llm_config=config, cdt_llm_config=config)
    rows = _add_model_users(representative_graph, subgraph, config)
    with CaptureQueriesContext(connection) as on_own_configs:
        _run(representative_graph)

    _switch_to_the_org_default(rows)
    with CaptureQueriesContext(connection) as on_the_default:
        _run(representative_graph)

    assert _default_models_queries(on_own_configs) == []
    assert len(_default_models_queries(on_the_default)) == 1
    [_, (session_data, _)] = published
    [subgraph_data] = session_data.unique_subgraph_list
    [table] = session_data.graph.classification_decision_table_node_list
    assert [
        node.agent_definition.llm.config.model
        for node in [*session_data.graph.agent_node_list, *subgraph_data.data.agent_node_list]
    ] + [table.prompts["triage"].llm_data.config.model] == ["query-count-model"] * 3
