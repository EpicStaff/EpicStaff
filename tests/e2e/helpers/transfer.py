"""Export jobs through the API: start one, poll it to the end, download the zip."""

import io
import zipfile

from helpers.api import ApiClient
from helpers.polling import poll

EXPORT_TIMEOUT_SECONDS = 60
FINISHED_JOB_STATUSES = frozenset({"completed", "failed"})


def run_export_job(client: ApiClient, path: str, body: dict) -> bytes:
    """POST `path` (an `export-jobs/` endpoint), wait for the job to complete and return its zip."""
    job_id = client.post(path, json=body, expect=202).json()["job_id"]
    job = poll(
        lambda: client.get(f"/api/transfer-jobs/{job_id}/").json(),
        lambda current: current["status"] in FINISHED_JOB_STATUSES,
        timeout=EXPORT_TIMEOUT_SECONDS,
        describe=f"export job {job_id} to finish",
    )
    assert job["status"] == "completed", job
    return client.get(f"/api/transfer-jobs/{job_id}/download/").content


def archive_member(archive: bytes, name: str) -> bytes:
    with zipfile.ZipFile(io.BytesIO(archive)) as opened:
        return opened.read(name)
