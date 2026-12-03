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
from django.db import IntegrityError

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


@pytest.fixture
def org(db):
    return Organization.objects.create(name="Org CopyRaceRetry")


def _make_python_code_tool(org, name="RaceTool") -> PythonCodeTool:
    code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
    return PythonCodeTool.objects.create(
        name=name, description="desc", python_code=code, org=org
    )


def _make_superadmin(email: str):
    # Cloning owned surfaces needs CREATE on surfaces; a superadmin holds every permission.
    return get_user_model().objects.create_user(
        email=email, password="StrongPass123!", is_superadmin=True
    )


def _make_mcp_tool(org, name="RaceMcp") -> McpTool:
    return McpTool.objects.create(
        name=name,
        org=org,
        transport="https://example.com/mcp",
        tool_name="some_tool",
    )


# ---- (a) concurrent copies of DIFFERENT source rows sharing a clean_base
# each get a unique name -- this is the actual production repro: bulk-copying
# several already-numbered siblings of the same base tool at once ----


@pytest.mark.django_db(transaction=True)
def test_python_code_tool_concurrent_copies_of_different_sources_sharing_clean_base():
    org = Organization.objects.create(name="Org PyToolNamespaceLock")
    # Three DIFFERENT source rows that all collapse to clean_base "Shared"
    # once ensure_unique_identifier strips the "#N" suffix -- mirrors the
    # real repro (source names "qweqwe #2" / "#3" / "#333").
    source_a = _make_python_code_tool(org, name="Shared #2")
    source_b = _make_python_code_tool(org, name="Shared #3")
    source_c = _make_python_code_tool(org, name="Shared #333")

    outcomes = run_concurrently(
        [
            lambda: PythonCodeToolCopyService().copy(source_a).instance.name,
            lambda: PythonCodeToolCopyService().copy(source_b).instance.name,
            lambda: PythonCodeToolCopyService().copy(source_c).instance.name,
        ]
    )

    for outcome in outcomes:
        assert not isinstance(outcome, Exception), outcome
    assert len(set(outcomes)) == 3  # every concurrent copy got a distinct name
    # existing numbers {2, 3, 333} -> the three lowest free slots are 4, 5, 6,
    # regardless of which thread's lock is acquired first.
    assert set(outcomes) == {"Shared #4", "Shared #5", "Shared #6"}


@pytest.mark.django_db(transaction=True)
def test_mcp_tool_concurrent_copies_of_different_sources_sharing_clean_base():
    org = Organization.objects.create(name="Org McpNamespaceLock")
    source_a = _make_mcp_tool(org, name="SharedMcp #2")
    source_b = _make_mcp_tool(org, name="SharedMcp #3")
    source_c = _make_mcp_tool(org, name="SharedMcp #333")

    outcomes = run_concurrently(
        [
            lambda: McpToolCopyService().copy(source_a).instance.name,
            lambda: McpToolCopyService().copy(source_b).instance.name,
            lambda: McpToolCopyService().copy(source_c).instance.name,
        ]
    )

    for outcome in outcomes:
        assert not isinstance(outcome, Exception), outcome
    assert len(set(outcomes)) == 3
    assert set(outcomes) == {"SharedMcp #4", "SharedMcp #5", "SharedMcp #6"}


# ---- (b) concurrent copies of the SAME source tool also still get unique
# names (the scenario the previous select_for_update-based fix targeted) ----


@pytest.mark.django_db(transaction=True)
def test_python_code_tool_concurrent_copies_of_same_source_get_unique_names():
    org = Organization.objects.create(name="Org PyToolSameSourceLock")
    source = _make_python_code_tool(org, name="ConcurrentTool")

    outcomes = run_concurrently(
        [lambda: PythonCodeToolCopyService().copy(source).instance.name for _ in range(5)]
    )

    for outcome in outcomes:
        assert not isinstance(outcome, Exception), outcome
    assert len(set(outcomes)) == 5
    assert set(outcomes) == {
        "ConcurrentTool #2",
        "ConcurrentTool #3",
        "ConcurrentTool #4",
        "ConcurrentTool #5",
        "ConcurrentTool #6",
    }


@pytest.mark.django_db(transaction=True)
def test_mcp_tool_concurrent_copies_of_same_source_get_unique_names():
    org = Organization.objects.create(name="Org McpSameSourceLock")
    source = _make_mcp_tool(org, name="ConcurrentMcp")

    outcomes = run_concurrently(
        [lambda: McpToolCopyService().copy(source).instance.name for _ in range(5)]
    )

    for outcome in outcomes:
        assert not isinstance(outcome, Exception), outcome
    assert len(set(outcomes)) == 5
    assert set(outcomes) == {
        "ConcurrentMcp #2",
        "ConcurrentMcp #3",
        "ConcurrentMcp #4",
        "ConcurrentMcp #5",
        "ConcurrentMcp #6",
    }


# ---- (b2) flow names are deduplicated per org, so concurrent flow
# copies and create-flow-from-version calls in the same org must serialize on
# the same (org, clean_base) advisory lock as the tool copies ----


@pytest.mark.django_db(transaction=True)
def test_graph_concurrent_copies_of_different_sources_sharing_clean_base():
    org = Organization.objects.create(name="Org GraphNamespaceLock")
    source_a = Graph.objects.create(name="SharedFlow #2", org=org)
    source_b = Graph.objects.create(name="SharedFlow #3", org=org)
    source_c = Graph.objects.create(name="SharedFlow #333", org=org)

    outcomes = run_concurrently(
        [
            lambda: GraphCopyService().copy(source_a, org_id=org.id).instance.name,
            lambda: GraphCopyService().copy(source_b, org_id=org.id).instance.name,
            lambda: GraphCopyService().copy(source_c, org_id=org.id).instance.name,
        ]
    )

    for outcome in outcomes:
        assert not isinstance(outcome, Exception), outcome
    assert set(outcomes) == {"SharedFlow #4", "SharedFlow #5", "SharedFlow #6"}


@pytest.mark.django_db(transaction=True)
def test_graph_concurrent_copies_of_same_source_get_unique_names():
    org = Organization.objects.create(name="Org GraphSameSourceLock")
    source = Graph.objects.create(name="ConcurrentFlow", org=org)

    outcomes = run_concurrently(
        [lambda: GraphCopyService().copy(source, org_id=org.id).instance.name for _ in range(5)]
    )

    for outcome in outcomes:
        assert not isinstance(outcome, Exception), outcome
    assert set(outcomes) == {
        "ConcurrentFlow #2",
        "ConcurrentFlow #3",
        "ConcurrentFlow #4",
        "ConcurrentFlow #5",
        "ConcurrentFlow #6",
    }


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


# ---- (b3) an agent copy names the agent and every surface it owns; agent and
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


# ---- (c) fallback 400 path: a forced/unrelated collision still raises
# IntegrityError immediately (no retry to mask it), so mixins.py's existing
# except IntegrityError -> clean 400 handler still has something to catch ----


@pytest.mark.django_db
def test_python_code_tool_copy_still_raises_integrity_error_on_forced_collision(
    org, monkeypatch
):
    source = _make_python_code_tool(org, name="RaceTool")
    # Pre-create the row the (forced) generated candidate will collide with.
    _make_python_code_tool(org, name="RaceTool #2")

    monkeypatch.setattr(
        "tables.services.copy_services.helpers.ensure_unique_identifier",
        lambda base_name, existing_names: "RaceTool #2",
    )

    with pytest.raises(IntegrityError):
        PythonCodeToolCopyService().copy(source).instance


@pytest.mark.django_db
def test_mcp_tool_copy_still_raises_integrity_error_on_forced_collision(
    org, monkeypatch
):
    source = _make_mcp_tool(org, name="RaceMcp")
    _make_mcp_tool(org, name="RaceMcp #2")

    monkeypatch.setattr(
        "tables.services.copy_services.helpers.ensure_unique_identifier",
        lambda base_name, existing_names: "RaceMcp #2",
    )

    with pytest.raises(IntegrityError):
        McpToolCopyService().copy(source).instance
