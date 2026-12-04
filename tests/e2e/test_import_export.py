"""Flow export and import through the API: export in one organization, import into another, run.

Export is a job: start it, poll /api/transfer-jobs/<id>/ until it completes, download the zip
(`export.json` inside). Import is synchronous for a zip without knowledge files. Flows are never
reused on import: importing the same file again creates a second flow named "<name> #2".
Done as the superadmin, the one bootstrap identity with flows export in both organizations.
"""

import io
import json
import zipfile
from dataclasses import dataclass

import pytest

from helpers.api import ApiClient, page_results
from helpers.bootstrap import unique_suffix
from helpers.flows import create_python_flow, run_flow_and_wait
from helpers.polling import poll, session_diagnostics

EXPORT_TIMEOUT_SECONDS = 60
FINISHED_JOB_STATUSES = frozenset({"completed", "failed"})
RUN_TIMEOUT_SECONDS = 180
FLOW_INPUTS = {"a": 2, "b": 3}


@dataclass(frozen=True)
class ExportedFlow:
    name: str
    archive: bytes


def export_flow(client: ApiClient, graph_id: int) -> bytes:
    """Run an export job for one flow and return the downloaded zip."""
    job_id = client.post(
        "/api/graphs/export-jobs/", json={"ids": [graph_id], "include_knowledge": False}, expect=202
    ).json()["job_id"]
    job = poll(
        lambda: client.get(f"/api/transfer-jobs/{job_id}/").json(),
        lambda current: current["status"] in FINISHED_JOB_STATUSES,
        timeout=EXPORT_TIMEOUT_SECONDS,
        describe=f"export job {job_id} to finish",
    )
    assert job["status"] == "completed", job
    return client.get(f"/api/transfer-jobs/{job_id}/download/").content


def import_flow(client: ApiClient, archive: bytes) -> dict:
    return client.post(
        "/api/graphs/import/",
        files={"file": ("flow.zip", archive, "application/zip")},
        expect=200,
    ).json()


def flows_named(client: ApiClient, name: str) -> list[dict]:
    flows = page_results(client.get("/api/graphs/", params={"limit": 1000}).json())
    return [flow for flow in flows if flow["name"] == name]


@pytest.fixture(scope="module")
def exported_flow(superadmin_client: ApiClient) -> ExportedFlow:
    name = f"e2e-export-{unique_suffix()}"
    flow = create_python_flow(superadmin_client, name)
    return ExportedFlow(name=name, archive=export_flow(superadmin_client, flow.graph_id))


def test_export_is_a_zip_with_the_flow(exported_flow: ExportedFlow) -> None:
    with zipfile.ZipFile(io.BytesIO(exported_flow.archive)) as archive:
        envelope = json.loads(archive.read("export.json"))
    assert envelope["main_entity"] == "Flow"
    assert [flow["name"] for flow in envelope["Flow"]] == [exported_flow.name]


def test_imported_flow_runs_in_another_organization(
    other_org_superadmin_client: ApiClient, exported_flow: ExportedFlow
) -> None:
    import_flow(other_org_superadmin_client, exported_flow.archive)

    [imported] = flows_named(other_org_superadmin_client, exported_flow.name)
    run = run_flow_and_wait(other_org_superadmin_client, imported["id"], FLOW_INPUTS, RUN_TIMEOUT_SECONDS)
    assert run.status == "end", session_diagnostics(other_org_superadmin_client, run.session_id)
    session = other_org_superadmin_client.get(f"/api/sessions/{run.session_id}/").json()
    assert session["status_data"]["variables"]["result"] == {"sum": 5}


def test_importing_the_same_file_again_creates_a_renamed_copy(
    other_org_superadmin_client: ApiClient, exported_flow: ExportedFlow
) -> None:
    if not flows_named(other_org_superadmin_client, exported_flow.name):
        import_flow(other_org_superadmin_client, exported_flow.archive)

    import_flow(other_org_superadmin_client, exported_flow.archive)

    assert len(flows_named(other_org_superadmin_client, exported_flow.name)) == 1
    assert len(flows_named(other_org_superadmin_client, f"{exported_flow.name} #2")) == 1
