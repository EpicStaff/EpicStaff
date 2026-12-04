"""Importing a flow export again reuses the dependencies the organization already holds.

Contract (src/django_app/tables/import_export/services/import_service.py `_import_single_entity`,
strategies/*.py `find_existing`, utils.py `ensure_unique_identifier`):
- the main entity is never reused: every import of a flow creates one, named `<name> #N` with the
  lowest free N from 2 when the name is taken (the source is `#1`, so the first re-import is `#2`
  and the next `#3`);
- a dependency is reused when the organization holds one with the same content (tools: name or an
  earlier numbered copy, code, venv, entrypoint, description, variables; agents: name, settings,
  LLM configs and surfaces; LLM configs: every field; surfaces: content and connected tools). The
  summary the import answers lists `created` and `reused` counts per entity type;
- a dependency that differs from the stored one is not reused: a new row is created and, because
  the name is taken, numbered (`<name> #2`); the stored row is never changed.
Run as the superadmin (flows export and create). A file is edited as JSON and uploaded as
`.json`, which the sync import takes like a zip.
"""

import pytest

from helpers.api import ApiClient
from helpers.transfer_flows import (
    AGENT_TYPE,
    FLOW_TYPE,
    LLM_CONFIG_TYPE,
    SURFACE_TYPE,
    TOOL_TYPE,
    DependencyFlow,
    build_dependency_flow,
    counts,
    export_flow,
    import_file,
    import_json,
    list_items,
    named_like,
)

IMPORT_PATH = "/api/graphs/import/"
CHANGED_CODE = 'def main(x):\n    return f"changed-{x}"'


@pytest.fixture(scope="module")
def source(superadmin_client: ApiClient, e2e_llm_config: dict) -> DependencyFlow:
    return build_dependency_flow(superadmin_client, e2e_llm_config)


@pytest.fixture(scope="module")
def archive(superadmin_client: ApiClient, source: DependencyFlow) -> bytes:
    return export_flow(superadmin_client, source.flow.graph_id).archive


def flow_names(client: ApiClient, source: DependencyFlow) -> list[str]:
    return sorted(flow["name"] for flow in named_like(list_items(client, "/api/graphs/"), source.flow.created["name"]))


def dependency_counts(client: ApiClient, source: DependencyFlow) -> dict[str, int]:
    """How many rows the organization holds under each dependency's name (numbered copies included)."""
    return {
        TOOL_TYPE: len(named_like(list_items(client, "/api/python-code-tool/"), source.tool["name"])),
        AGENT_TYPE: len(named_like(list_items(client, "/api/agent-definitions/"), source.agent["name"])),
        SURFACE_TYPE: len(named_like(list_items(client, "/api/surfaces/"), source.surface["name"])),
        LLM_CONFIG_TYPE: len(
            named_like(list_items(client, "/api/llm-configs/"), source.llm_config["custom_name"], key="custom_name")
        ),
    }


def test_reimporting_twice_makes_flows_but_reuses_every_dependency(
    superadmin_client: ApiClient, source: DependencyFlow, archive: bytes
) -> None:
    before = dependency_counts(superadmin_client, source)
    assert before == {TOOL_TYPE: 1, AGENT_TYPE: 1, SURFACE_TYPE: 1, LLM_CONFIG_TYPE: 1}

    first = import_file(superadmin_client, IMPORT_PATH, archive).json()
    second = import_file(superadmin_client, IMPORT_PATH, archive).json()

    name = source.flow.created["name"]
    assert flow_names(superadmin_client, source) == sorted([name, f"{name} #2", f"{name} #3"])
    for summary in (first, second):
        assert counts(summary, FLOW_TYPE) == (1, 0)
        for entity_type in (TOOL_TYPE, AGENT_TYPE, SURFACE_TYPE, LLM_CONFIG_TYPE):
            assert counts(summary, entity_type) == (0, 1), (entity_type, summary[entity_type])
    assert dependency_counts(superadmin_client, source) == before


def test_imported_flow_points_at_the_reused_dependencies(
    superadmin_client: ApiClient, source: DependencyFlow, archive: bytes
) -> None:
    summary = import_file(superadmin_client, IMPORT_PATH, archive).json()

    [created_flow] = summary[FLOW_TYPE]["created"]["items"]
    imported = superadmin_client.get(f"/api/graphs/{created_flow['id']}/").json()
    [task_node] = imported["task_node_list"]
    agent_id = task_node["agent_definition"]
    assert (agent_id["id"] if isinstance(agent_id, dict) else agent_id) == source.agent["id"]
    surface_ids = [surface["id"] if isinstance(surface, dict) else surface for surface in task_node["surface_list"]]
    assert surface_ids == [source.surface["id"]]


def test_a_changed_tool_is_not_reused(superadmin_client: ApiClient, source: DependencyFlow, archive: bytes) -> None:
    envelope = export_flow(superadmin_client, source.flow.graph_id).envelope
    [tool_entry] = [entry for entry in envelope[TOOL_TYPE] if entry["id"] == source.tool["id"]]
    tool_entry["python_code"]["code"] = CHANGED_CODE
    tools_before = len(named_like(list_items(superadmin_client, "/api/python-code-tool/"), source.tool["name"]))

    summary = import_json(superadmin_client, IMPORT_PATH, envelope)

    assert counts(summary, TOOL_TYPE) == (1, 0)
    tools = named_like(list_items(superadmin_client, "/api/python-code-tool/"), source.tool["name"])
    assert len(tools) == tools_before + 1
    [copy] = [tool for tool in tools if tool["name"] != source.tool["name"]]
    assert copy["python_code"]["code"] == CHANGED_CODE
    original = superadmin_client.get(f"/api/python-code-tool/{source.tool['id']}/").json()
    assert original["python_code"]["code"] == source.tool["python_code"]["code"]
    # What did not change is still reused.
    assert counts(summary, AGENT_TYPE) == (0, 1)
    assert counts(summary, LLM_CONFIG_TYPE) == (0, 1)


def test_a_changed_agent_is_not_reused(superadmin_client: ApiClient, source: DependencyFlow) -> None:
    envelope = export_flow(superadmin_client, source.flow.graph_id).envelope
    [agent_entry] = [entry for entry in envelope[AGENT_TYPE] if entry["id"] == source.agent["id"]]
    agent_entry["instruction_list"] = [{"name": "main", "content": "A different instruction."}]

    summary = import_json(superadmin_client, IMPORT_PATH, envelope)

    assert counts(summary, AGENT_TYPE) == (1, 0)
    [created] = summary[AGENT_TYPE]["created"]["items"]
    assert created["id"] != source.agent["id"]
    assert created["name"] != source.agent["name"]
    assert created["name"].startswith(f"{source.agent['name']} #")
    assert superadmin_client.get(f"/api/agent-definitions/{source.agent['id']}/").json()["name"] == source.agent["name"]
    assert counts(summary, LLM_CONFIG_TYPE) == (0, 1)
