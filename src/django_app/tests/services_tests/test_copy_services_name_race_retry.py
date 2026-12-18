"""Bulk-copy races.

History of this file, since the fix went through two iterations before
landing on the real root cause:

1. First attempt: a bounded in-process retry (MAX_COPY_NAME_ATTEMPTS = 3) on
   IntegrityError. Insufficient — a large enough concurrent burst against the
   SAME source tool could exhaust the retry cap.
2. Second attempt: `select_for_update()` on the SOURCE row before generating
   the candidate name. This serializes concurrent copies of the SAME source
   row, but a live repro (bulk-copying several already-numbered siblings of
   one base tool, e.g. "qweqwe #2", "qweqwe #3", "qweqwe #333", all at once)
   showed it still failed most of the time. Root cause: `ensure_unique_identifier`
   strips any trailing "#N" suffix before computing the next free number, so
   DIFFERENT source rows ("qweqwe #2" and "qweqwe #3") both collapse to the
   same clean_base ("qweqwe") and race for the same generated name — a
   source-row lock does nothing for that, since the contended resource is the
   (org, clean_base) *name family*, not any single source row.
3. Current fix: a transaction-scoped Postgres advisory lock
   (`pg_advisory_xact_lock`) keyed on `(org_id, clean_base)`, held for the
   whole generate-name -> insert step. This serializes ALL concurrent copies
   that would land in the same name family, regardless of which source row
   each one started from.
"""

import pytest
from django.contrib.auth import get_user_model

from agents.models import AgentDefinition, Surface
from agents.services.agent_definition_copy_service import AgentDefinitionCopyService
from tables.graph_versioning.services import GraphVersioningService
from tables.models import Graph
from tables.models.mcp_models import McpTool
from tables.models.python_models import PythonCode, PythonCodeTool
from rbac.models import Organization
from tables.services.copy_services.graph_copy_service import GraphCopyService
from tables.services.copy_services.mcp_tool_copy_service import McpToolCopyService
from tables.services.copy_services.python_code_tool_copy_service import (
    PythonCodeToolCopyService,
)
from tests.helpers import run_concurrently


def _make_python_code_tool(org, name) -> PythonCodeTool:
    code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
    return PythonCodeTool.objects.create(
        name=name, description="desc", python_code=code, org=org
    )


def _make_superadmin(email: str):
    # Cloning owned surfaces needs CREATE on surfaces; a superadmin holds every permission.
    return get_user_model().objects.create_user(
        email=email, password="StrongPass123!", is_superadmin=True
    )


def _make_mcp_tool(org, name) -> McpTool:
    return McpTool.objects.create(
        name=name,
        org=org,
        transport="https://example.com/mcp",
        tool_name="some_tool",
    )


# ---- concurrent copies of DIFFERENT source rows sharing a clean_base each get
# a unique name -- the production repro: bulk-copying several already-numbered
# siblings of the same base at once ----


def _copy_python_tool(source, org):
    return PythonCodeToolCopyService().copy(source).instance.name


def _copy_mcp_tool(source, org):
    return McpToolCopyService().copy(source).instance.name


def _copy_graph(source, org):
    return GraphCopyService().copy(source, org_id=org.id).instance.name


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("make_source", "copy_source"),
    [
        pytest.param(_make_python_code_tool, _copy_python_tool, id="python-code-tool"),
        pytest.param(_make_mcp_tool, _copy_mcp_tool, id="mcp-tool"),
        pytest.param(
            lambda org, name: Graph.objects.create(name=name, org=org),
            _copy_graph,
            id="flow",
        ),
    ],
)
def test_concurrent_copies_of_sources_sharing_a_clean_base_get_unique_names(
    make_source, copy_source
):
    org = Organization.objects.create(name="Org NamespaceLock")
    # "Shared #2" / "#3" / "#333" all collapse to clean_base "Shared".
    sources = [make_source(org, name) for name in ("Shared #2", "Shared #3", "Shared #333")]

    outcomes = run_concurrently(
        [lambda source=source: copy_source(source, org) for source in sources]
    )

    for outcome in outcomes:
        assert not isinstance(outcome, Exception), outcome
    # existing numbers {2, 3, 333} -> the three lowest free slots.
    assert set(outcomes) == {"Shared #4", "Shared #5", "Shared #6"}


@pytest.mark.django_db(transaction=True)
def test_concurrent_create_graph_from_same_version_get_unique_names():
    org = Organization.objects.create(name="Org GraphFromVersionLock")
    source = Graph.objects.create(name="VersionedFlow", org=org)
    version = GraphVersioningService().save_version(source, name="v1")

    def _create_from_version() -> str:
        result = GraphVersioningService().create_graph_from_version(version)
        return Graph.objects.get(pk=result["graph_id"]).name

    outcomes = run_concurrently([_create_from_version for _ in range(4)])

    for outcome in outcomes:
        assert not isinstance(outcome, Exception), outcome
    assert set(outcomes) == {
        "VersionedFlow from v1",
        "VersionedFlow from v1 #2",
        "VersionedFlow from v1 #3",
        "VersionedFlow from v1 #4",
    }


# ---- an agent copy names the agent and every surface it owns; agent and
# surface names share the advisory-lock key space, so copies taking those locks
# in different orders could deadlock ----


@pytest.mark.django_db(transaction=True)
def test_agent_concurrent_copies_of_same_source_get_unique_names():
    org = Organization.objects.create(name="Org AgentSameSourceLock")
    source = AgentDefinition.objects.create(org=org, name="ConcurrentAgent")
    Surface.objects.create(org=org, name="ConcurrentNotes", owner_agent=source)
    user = _make_superadmin("agent-same-source@example.com")

    def _copy() -> tuple[str, str]:
        new_agent = AgentDefinitionCopyService().copy(source, org_id=org.id, user=user).instance
        return new_agent.name, Surface.objects.get(owner_agent=new_agent).name

    outcomes = run_concurrently([_copy for _ in range(4)])

    for outcome in outcomes:
        assert not isinstance(outcome, Exception), outcome
    assert {agent_name for agent_name, _ in outcomes} == {
        "ConcurrentAgent #2",
        "ConcurrentAgent #3",
        "ConcurrentAgent #4",
        "ConcurrentAgent #5",
    }
    assert {surface_name for _, surface_name in outcomes} == {
        "ConcurrentNotes #2",
        "ConcurrentNotes #3",
        "ConcurrentNotes #4",
        "ConcurrentNotes #5",
    }


@pytest.mark.django_db(transaction=True)
def test_agent_copies_locking_crossed_name_families_do_not_deadlock():
    org = Organization.objects.create(name="Org AgentCrossedLock")
    # Each agent owns a surface named like the other agent: unsorted lock
    # acquisition would take "Alpha" then "Beta" in one copy and the reverse
    # in the other.
    alpha = AgentDefinition.objects.create(org=org, name="Alpha")
    beta = AgentDefinition.objects.create(org=org, name="Beta")
    Surface.objects.create(org=org, name="Beta", owner_agent=alpha)
    Surface.objects.create(org=org, name="Alpha", owner_agent=beta)
    user = _make_superadmin("agent-crossed-lock@example.com")

    outcomes = run_concurrently(
        [
            lambda: AgentDefinitionCopyService().copy(alpha, org_id=org.id, user=user).instance.name,
            lambda: AgentDefinitionCopyService().copy(beta, org_id=org.id, user=user).instance.name,
        ]
        * 2
    )

    for outcome in outcomes:
        assert not isinstance(outcome, Exception), outcome
    assert set(outcomes) == {"Alpha #2", "Alpha #3", "Beta #2", "Beta #3"}
