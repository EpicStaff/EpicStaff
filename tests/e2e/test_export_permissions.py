"""A flow export leaves out the dependencies its exporter may not export, and says which.

Contract (src/django_app/tables/import_export/permissions.py `EXPORT_RESOURCE_MAP`,
export_exclusions.py `ExcludedEntityRecorder`, services/transfer_jobs/runner.py `_export`):
- starting a flow export needs `flows:export`; a dependency of type agent, tool, knowledge
  collection or subflow is bundled only when the exporter also holds `export` on its resource
  (`read` is not enough). Surfaces, LLM configs, webhooks and labels are always bundled;
- the export itself succeeds. What it left out comes back on the finished job as
  `result.excluded`: one `{entity_type, entity_id, name}` per entity (there is no response
  header for it). `name` is filled only when the exporter holds `read` on that resource, so the
  exclusion never names what the exporter cannot see;
- whatever is reachable only through an excluded dependency goes with it: without the agent,
  its LLM config is not in the file either;
- a copy-paste (partial) export of nodes applies the same rule.
Flows are created by the superadmin; the exporters are JWT members that only export.
"""

import pytest

from helpers.api import ApiClient
from helpers.transfer_flows import (
    AGENT_TYPE,
    LLM_CONFIG_TYPE,
    TOOL_TYPE,
    DependencyFlow,
    ExportRun,
    build_dependency_flow,
    export_flow,
    run_export,
)

EXCLUDED_TYPES = {AGENT_TYPE, TOOL_TYPE}


@pytest.fixture(scope="module")
def source(superadmin_client: ApiClient, e2e_llm_config: dict) -> DependencyFlow:
    return build_dependency_flow(superadmin_client, e2e_llm_config)


def exported_ids(run: ExportRun, entity_type: str) -> set[int]:
    return {entry["id"] for entry in run.envelope.get(entity_type, [])}


def excluded_names(run: ExportRun) -> dict[str, str | None]:
    return {item["entity_type"]: item["name"] for item in run.excluded}


def assert_without_agent_and_tool(run: ExportRun, source: DependencyFlow) -> None:
    assert source.agent["id"] not in exported_ids(run, AGENT_TYPE)
    assert source.tool["id"] not in exported_ids(run, TOOL_TYPE)
    assert not exported_ids(run, LLM_CONFIG_TYPE), "the LLM config is reachable only through the excluded agent"
    archive_text = run.archive_text
    assert source.agent["name"] not in archive_text
    assert source.tool["name"] not in archive_text
    assert run.excluded_ids >= {(AGENT_TYPE, source.agent["id"]), (TOOL_TYPE, source.tool["id"])}
    assert {item["entity_type"] for item in run.excluded} <= EXCLUDED_TYPES


def test_exporter_with_export_on_agents_and_tools_gets_everything(
    exporter_with_export_client: ApiClient, source: DependencyFlow
) -> None:
    run = export_flow(exporter_with_export_client, source.flow.graph_id)

    assert source.agent["id"] in exported_ids(run, AGENT_TYPE)
    assert source.tool["id"] in exported_ids(run, TOOL_TYPE)
    assert source.llm_config["id"] in exported_ids(run, LLM_CONFIG_TYPE)
    assert run.job["result"] == {"excluded": []}


def test_read_without_export_leaves_out_agents_and_tools_and_names_them(
    exporter_read_only_client: ApiClient, source: DependencyFlow
) -> None:
    run = export_flow(exporter_read_only_client, source.flow.graph_id)

    assert_without_agent_and_tool(run, source)
    assert excluded_names(run) == {AGENT_TYPE: source.agent["name"], TOOL_TYPE: source.tool["name"]}
    assert [flow["id"] for flow in run.envelope["Flow"]] == [source.flow.graph_id]


def test_exclusions_hide_the_names_of_what_the_exporter_cannot_read(
    exporter_blind_client: ApiClient, source: DependencyFlow
) -> None:
    run = export_flow(exporter_blind_client, source.flow.graph_id)

    assert_without_agent_and_tool(run, source)
    assert excluded_names(run) == {AGENT_TYPE: None, TOOL_TYPE: None}


def test_partial_export_leaves_out_the_same_dependencies(
    exporter_read_only_client: ApiClient, exporter_with_export_client: ApiClient, source: DependencyFlow
) -> None:
    path = f"/api/graphs/{source.flow.graph_id}/partial-export-jobs/"
    body = {"task_node_list": [source.task_node_id]}

    restricted = run_export(exporter_read_only_client, path, body)
    complete = run_export(exporter_with_export_client, path, body)

    assert_without_agent_and_tool(restricted, source)
    assert excluded_names(restricted) == {AGENT_TYPE: source.agent["name"], TOOL_TYPE: source.tool["name"]}
    assert source.agent["id"] in exported_ids(complete, AGENT_TYPE)
    assert source.tool["id"] in exported_ids(complete, TOOL_TYPE)
    assert complete.job["result"] == {"excluded": []}
