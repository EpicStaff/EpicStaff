"""Flows with dependencies, export runs and import summaries, shared by the transfer tests.

A flow's export bundles what it uses: Start -> Task (agent) -> End pulls in the agent, the LLM
config the agent runs on, the surface the task attaches and the python tool that surface connects.
An import answers a summary keyed by entity type (`{"created": {"count", "items"}, "reused": ...}`):
a dependency an organization already holds with the same content is reused, anything else is created.
"""

import json
from dataclasses import dataclass

import httpx

from helpers.api import ApiClient, page_results
from helpers.flows import CreatedFlow
from helpers.python_tools import connection, create_python_tool, create_surface
from helpers.tool_flows import create_tool_agent, create_tool_flow
from helpers.transfer import EXPORT_TIMEOUT_SECONDS, FINISHED_JOB_STATUSES, archive_member
from helpers.polling import poll

LIST_LIMIT = 1000
AGENT_TYPE = "AgentDefinition"
TOOL_TYPE = "PythonCodeTool"
SURFACE_TYPE = "Surface"
LLM_CONFIG_TYPE = "LLMConfig"
FLOW_TYPE = "Flow"
PLACEHOLDER_TOOL_NAME = "e2e_transfer_placeholder"


@dataclass(frozen=True)
class DependencyFlow:
    """A flow whose only task runs `agent` with `surface`, which connects `tool`."""

    flow: CreatedFlow
    agent: dict
    tool: dict
    surface: dict
    llm_config: dict

    @property
    def task_node_id(self) -> int:
        [task_node] = self.flow.saved["task_node_list"]
        return task_node["id"]


def build_dependency_flow(client: ApiClient, llm_config: dict) -> DependencyFlow:
    """Create a tool, a surface connecting it, an agent on `llm_config` and a flow using them."""
    tool = create_python_tool(client)
    surface = create_surface(client, python_tools=[connection(tool["id"])])
    agent = create_tool_agent(client, llm_config["id"])
    flow = create_tool_flow(
        client,
        agent_definition_id=agent["id"],
        surface_ids=[surface["id"]],
        # Not the tool's own name: the task instruction carries it, and the export tests look for
        # that name in the file to prove the tool was left out.
        tool_name=PLACEHOLDER_TOOL_NAME,
        arguments={"x": 1},
    )
    return DependencyFlow(flow=flow, agent=agent, tool=tool, surface=surface, llm_config=llm_config)


@dataclass(frozen=True)
class ExportRun:
    """A finished export job (its `result` carries the exclusions) and the zip it produced."""

    job: dict
    archive: bytes

    @property
    def envelope(self) -> dict:
        return json.loads(archive_member(self.archive, "export.json"))

    @property
    def archive_text(self) -> str:
        """The envelope as written, for checking that a name appears nowhere in the file."""
        return archive_member(self.archive, "export.json").decode()

    @property
    def excluded(self) -> list[dict]:
        return self.job["result"]["excluded"]

    @property
    def excluded_ids(self) -> set[tuple[str, int]]:
        return {(item["entity_type"], item["entity_id"]) for item in self.excluded}


def run_export(client: ApiClient, path: str, body: dict) -> ExportRun:
    """POST `path` (an `export-jobs/` endpoint), wait for the job and download its zip."""
    job_id = client.post(path, json=body, expect=202).json()["job_id"]
    job = poll(
        lambda: client.get(f"/api/transfer-jobs/{job_id}/").json(),
        lambda current: current["status"] in FINISHED_JOB_STATUSES,
        timeout=EXPORT_TIMEOUT_SECONDS,
        describe=f"export job {job_id} to finish",
    )
    assert job["status"] == "completed", job
    return ExportRun(job=job, archive=client.get(f"/api/transfer-jobs/{job_id}/download/").content)


def export_flow(client: ApiClient, graph_id: int) -> ExportRun:
    return run_export(client, "/api/graphs/export-jobs/", {"ids": [graph_id], "include_knowledge": False})


def import_file(
    client: ApiClient,
    path: str,
    content: bytes,
    *,
    file_name: str = "export.zip",
    content_type: str = "application/zip",
    expect: int | None = 200,
) -> httpx.Response:
    """POST a multipart upload (`file`) to an `import` endpoint."""
    return client.post(path, files={"file": (file_name, content, content_type)}, expect=expect)


def import_json(client: ApiClient, path: str, envelope: dict) -> dict:
    """Import an envelope as a plain `.json` file (the sync imports take it as well as a zip)."""
    return import_file(
        client, path, json.dumps(envelope).encode(), file_name="export.json", content_type="application/json"
    ).json()


def counts(summary: dict, entity_type: str) -> tuple[int, int]:
    """`(created, reused)` of an entity type in an import summary; (0, 0) when the file held none."""
    entry = summary.get(entity_type)
    if entry is None:
        return 0, 0
    return entry["created"]["count"], entry["reused"]["count"]


def list_items(client: ApiClient, path: str) -> list[dict]:
    return page_results(client.get(path, params={"limit": LIST_LIMIT}).json())


def named_like(items: list[dict], base_name: str, key: str = "name") -> list[dict]:
    """Items called `base_name` or one of its numbered copies (`<base_name> #N`)."""
    return [item for item in items if item[key] == base_name or item[key].startswith(f"{base_name} #")]
