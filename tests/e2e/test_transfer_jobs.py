"""Transfer jobs (`/api/transfer-jobs/`): the caller's own export jobs, from start to cleanup.

An export is a job: `POST .../export-jobs/` answers 202 with a `job_id`; the job goes
queued -> running -> completed (or failed), and a completed export has a zip to download.
A job belongs to the user who started it, in the organization it was started in: any other
caller (another user of that organization, or the same user acting in another organization)
gets 404 for it, and so does a malformed id. A job is removed with `DELETE` (204) or all at
once with `POST clear/` (running ones are kept); the removal also deletes its archive.

Runs on organizations created for this module, as the superadmin (who holds flows export
everywhere), so the job lists hold exactly the jobs started here. Exports are throttled to
120 an hour per user and at most 3 may be unfinished at once, so each test starts few.
"""

import json
from collections.abc import Iterator

import pytest

from helpers.accounts import create_account, jwt_client, login
from helpers.api import BASE_URL, ApiClient, assert_error, page_results
from helpers.bootstrap import unique_suffix
from helpers.flows import create_flow
from helpers.payloads import start_end_flow_save_payload
from helpers.polling import poll
from helpers.redaction import Secret
from helpers.transfer import EXPORT_TIMEOUT_SECONDS, FINISHED_JOB_STATUSES, archive_member

STATUS_ORDER = ["queued", "running", "completed"]
UNKNOWN_JOB_ID = "00000000-0000-4000-8000-000000000000"


def new_org(superadmin_client: ApiClient, superadmin_access_token: Secret, prefix: str) -> tuple[dict, ApiClient]:
    organization = superadmin_client.post(
        "/api/admin/organizations/", json={"name": f"{prefix}-{unique_suffix()}"}, expect=201
    ).json()
    return organization, ApiClient.with_jwt(BASE_URL, superadmin_access_token, organization["id"])


def make_flow(client: ApiClient) -> dict:
    return create_flow(client, f"e2e-job-flow-{unique_suffix()}", start_end_flow_save_payload).saved


def start_export(client: ApiClient, graph_id: int) -> str:
    return client.post(
        "/api/graphs/export-jobs/", json={"ids": [graph_id], "include_knowledge": False}, expect=202
    ).json()["job_id"]


def wait_for_end(client: ApiClient, job_id: str, seen: list[str] | None = None) -> dict:
    def fetch() -> dict:
        job = client.get(f"/api/transfer-jobs/{job_id}/").json()
        if seen is not None:
            seen.append(job["status"])
        return job

    return poll(
        fetch,
        lambda job: job["status"] in FINISHED_JOB_STATUSES,
        timeout=EXPORT_TIMEOUT_SECONDS,
        interval=0.2,
        describe=f"export job {job_id} to finish",
    )


@pytest.fixture(scope="module")
def jobs_org(superadmin_client: ApiClient, superadmin_access_token: Secret) -> Iterator[tuple[dict, ApiClient]]:
    organization, client = new_org(superadmin_client, superadmin_access_token, "e2e-jobs")
    yield organization, client
    client.close()


@pytest.fixture(scope="module")
def owner_client(jobs_org: tuple[dict, ApiClient]) -> ApiClient:
    return jobs_org[1]


@pytest.fixture(scope="module")
def exported_flow(owner_client: ApiClient) -> dict:
    return make_flow(owner_client)


@pytest.fixture(scope="module")
def job_states(owner_client: ApiClient, exported_flow: dict) -> tuple[dict, list[str]]:
    """The completed export job of `exported_flow` and the statuses seen while waiting for it."""
    seen: list[str] = []
    job_id = start_export(owner_client, exported_flow["id"])
    return wait_for_end(owner_client, job_id, seen), seen


@pytest.fixture(scope="module")
def completed_job(job_states: tuple[dict, list[str]]) -> dict:
    return job_states[0]


@pytest.fixture(scope="module")
def other_member_client(
    superadmin_client: ApiClient,
    anonymous_client: ApiClient,
    jobs_org: tuple[dict, ApiClient],
    viewer_role_id: int,
) -> Iterator[ApiClient]:
    """Another user of the same organization (a Viewer: no permission is needed to see own jobs)."""
    organization, _ = jobs_org
    account = create_account(superadmin_client, org_id=organization["id"], role_id=viewer_role_id, prefix="e2e-jobs")
    client = jwt_client(login(anonymous_client, account), organization["id"])
    yield client
    client.close()


def test_job_goes_through_its_statuses_to_completed(job_states: tuple[dict, list[str]]) -> None:
    job, seen = job_states

    assert job["status"] == "completed"
    assert job["kind"] == "export"
    assert job["main_entity"] == "Flow"
    assert job["file_name"].endswith(".zip")
    assert job["error"] is None
    assert job["finished_at"] is not None
    assert job["expires_at"] is not None
    # Statuses only ever move forward: queued, running, completed.
    positions = [STATUS_ORDER.index(status) for status in seen]
    assert positions == sorted(positions), seen


def test_list_holds_the_job_and_filters_by_kind_and_status(owner_client: ApiClient, completed_job: dict) -> None:
    def ids(**params: object) -> list[str]:
        return [job["id"] for job in page_results(owner_client.get("/api/transfer-jobs/", params=params).json())]

    assert completed_job["id"] in ids()
    assert completed_job["id"] in ids(kind="export")
    assert completed_job["id"] in ids(status="completed")
    assert completed_job["id"] not in ids(kind="import")
    assert completed_job["id"] not in ids(status="failed")
    owner_client.get("/api/transfer-jobs/", params={"status": "no-such-status"}, expect=400)


def test_completed_job_downloads_its_archive(owner_client: ApiClient, completed_job: dict, exported_flow: dict) -> None:
    response = owner_client.get(f"/api/transfer-jobs/{completed_job['id']}/download/")

    assert response.headers["content-type"] == "application/zip"
    assert completed_job["file_name"] in response.headers["content-disposition"]
    envelope = json.loads(archive_member(response.content, "export.json"))
    assert [flow["name"] for flow in envelope["Flow"]] == [exported_flow["name"]]


def test_download_ticket_opens_the_archive_once_without_credentials(
    owner_client: ApiClient, anonymous_client: ApiClient, completed_job: dict
) -> None:
    ticket = owner_client.post(f"/api/transfer-jobs/{completed_job['id']}/download-ticket/").json()

    first = anonymous_client.get(ticket["download_url"])
    assert first.headers["content-type"] == "application/zip"
    assert first.content.startswith(b"PK")

    assert_error(anonymous_client.get(ticket["download_url"], expect=None), 404, "not_found")


def test_job_of_another_user_is_not_found(other_member_client: ApiClient, completed_job: dict) -> None:
    job_path = f"/api/transfer-jobs/{completed_job['id']}/"

    assert_error(other_member_client.get(job_path, expect=None), 404, "not_found")
    assert_error(other_member_client.get(f"{job_path}download/", expect=None), 404, "not_found")
    assert_error(other_member_client.post(f"{job_path}download-ticket/", expect=None), 404, "not_found")
    assert_error(other_member_client.delete(job_path, expect=None), 404, "not_found")
    assert completed_job["id"] not in [
        job["id"] for job in page_results(other_member_client.get("/api/transfer-jobs/").json())
    ]


def test_job_is_not_found_from_another_organization(
    other_org_superadmin_client: ApiClient, completed_job: dict
) -> None:
    """The same user acting in a different organization does not see the job either."""
    job_path = f"/api/transfer-jobs/{completed_job['id']}/"

    assert_error(other_org_superadmin_client.get(job_path, expect=None), 404, "not_found")
    assert_error(other_org_superadmin_client.get(f"{job_path}download/", expect=None), 404, "not_found")
    assert completed_job["id"] not in [
        job["id"] for job in page_results(other_org_superadmin_client.get("/api/transfer-jobs/").json())
    ]


@pytest.mark.parametrize("job_id", [UNKNOWN_JOB_ID, "not-a-uuid"], ids=["unknown", "malformed"])
def test_unknown_or_malformed_job_id_is_not_found(owner_client: ApiClient, job_id: str) -> None:
    for suffix in ("", "download/"):
        assert_error(owner_client.get(f"/api/transfer-jobs/{job_id}/{suffix}", expect=None), 404, "not_found")


def test_removing_a_job_drops_it_and_its_archive(owner_client: ApiClient, exported_flow: dict) -> None:
    job_id = start_export(owner_client, exported_flow["id"])
    wait_for_end(owner_client, job_id)

    owner_client.delete(f"/api/transfer-jobs/{job_id}/", expect=204)

    assert_error(owner_client.get(f"/api/transfer-jobs/{job_id}/", expect=None), 404, "not_found")
    assert_error(owner_client.get(f"/api/transfer-jobs/{job_id}/download/", expect=None), 404, "not_found")


def test_clear_removes_the_finished_jobs_of_the_caller(
    superadmin_client: ApiClient, superadmin_access_token: Secret
) -> None:
    _, client = new_org(superadmin_client, superadmin_access_token, "e2e-jobs-clear")
    try:
        graph = make_flow(client)
        job_ids = [start_export(client, graph["id"]) for _ in range(2)]
        for job_id in job_ids:
            wait_for_end(client, job_id)

        cleared = client.post("/api/transfer-jobs/clear/").json()

        assert cleared == {"deleted": 2}
        assert page_results(client.get("/api/transfer-jobs/").json()) == []
        assert client.post("/api/transfer-jobs/clear/").json() == {"deleted": 0}
    finally:
        client.close()
