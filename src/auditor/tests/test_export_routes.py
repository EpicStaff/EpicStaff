import json
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from fakeredis import FakeAsyncRedis
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.controllers.export_routes import build_export_router
from app.core import settings
from app.domains.sessions.domain import SESSIONS
from app.domains.user_actions.domain import USER_ACTIONS
from app.main import register_exception_handlers
from app.services.export_job_service import ExportJobService
from src.shared.audit.export_jobs import JOB_KEY_PREFIX
from src.shared.models import SessionAuditEvent, UserAction, UserActionEvent
from tests._auth import ORG_CREATED_AT, auth
from tests._fakes import InMemoryFakeRepository

pytestmark = pytest.mark.asyncio

EXPORT_PATH = "/api/audit/sessions/export"
NOW = datetime.now(timezone.utc)


def _event(event_id: str = "evt-1", *, org_id: int = 7, seconds: int = 0, **fields):
    return SessionAuditEvent(
        **{
            "id": event_id,
            "session_id": 1,
            "kind": "event",
            "event_time": NOW + timedelta(seconds=seconds),
            "org_id": org_id,
            **fields,
        }
    )


class ExportService:
    """The export routes over an in-memory repository, a fake Redis and a temp export dir."""

    def __init__(self, app: FastAPI, client: AsyncClient, export_dir, redis_client):
        self.app = app
        self.redis_client = redis_client
        self.client = client
        self.export_dir = export_dir

    @property
    def jobs(self) -> ExportJobService:
        return self.app.state.export_job_service

    def store(self, events: list[SessionAuditEvent]) -> None:
        self.app.state.repositories = {SESSIONS.name: InMemoryFakeRepository(events)}

    async def export(self, body: dict | None = None) -> str:
        response = await self.client.post(EXPORT_PATH, json={"format": "json", **(body or {})})
        assert response.status_code == 200
        return response.json()["job_id"]

    async def download(self, job_id: str):
        return await self.client.get(f"{EXPORT_PATH}/{job_id}")


@pytest_asyncio.fixture
async def service(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "AUDITOR_EXPORT_DATA_DIR", str(tmp_path))
    app = FastAPI()
    app.include_router(build_export_router(SESSIONS))
    register_exception_handlers(app)
    app.state.repositories = {SESSIONS.name: InMemoryFakeRepository([_event()])}
    redis_client = FakeAsyncRedis(decode_responses=True)
    app.state.export_job_service = ExportJobService(redis_client)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test", headers=auth()) as client:
        yield ExportService(app, client, tmp_path, redis_client)


async def test_export_is_written_to_the_export_dir_and_downloadable(service):
    service.store([_event("evt-1"), _event("evt-other-org", org_id=999)])

    job_id = await service.export()
    response = await service.download(job_id)

    assert response.status_code == 200
    assert [row["id"] for row in json.loads(response.content)] == ["evt-1"]
    # The manager's cleanup sweep looks for the file under this exact name.
    assert (service.export_dir / f"{job_id}.json").exists()


async def test_download_of_a_pending_job_returns_202(service):
    await service.jobs.create_job(
        domain="sessions", job_id="job-pending", org_id=7, user_id=42,
        ttl_seconds=3600, format="json", org_created_at=ORG_CREATED_AT,
    )

    response = await service.download("job-pending")

    assert response.status_code == 202
    assert response.json() == {"status": "pending"}


@pytest.mark.parametrize(
    ("method", "caller"),
    [
        ("GET", {"user_id": 999}),
        # A user who lost export rights in the job's org must not reach it through
        # a token minted for another org they belong to.
        ("GET", {"org_id": 999}),
        ("DELETE", {"user_id": 999}),
    ],
    ids=["download-by-another-user", "download-from-another-org", "delete-by-another-user"],
)
async def test_another_callers_job_looks_like_it_does_not_exist(service, method, caller):
    job_id = await service.export()

    response = await service.client.request(
        method, f"{EXPORT_PATH}/{job_id}", headers=auth(**caller)
    )

    assert response.status_code == 404
    assert (service.export_dir / f"{job_id}.json").exists()


@pytest.mark.parametrize(
    "created_at",
    [ORG_CREATED_AT - 1, "not-a-number"],
    ids=["created-before-the-organization", "non-numeric-creation-time"],
)
async def test_job_of_a_deleted_organization_with_the_same_id_looks_like_it_does_not_exist(
    service, created_at
):
    """Same user id and org id as the caller, but the job is older than the caller's
    organization: it belongs to a deleted organization the id was reused from."""
    completed_job_id = await service.export()
    await service.jobs.create_job(
        domain=SESSIONS.name, job_id="job-pending", org_id=7, user_id=42,
        ttl_seconds=3600, format="json", org_created_at=ORG_CREATED_AT,
    )
    for job_id in (completed_job_id, "job-pending"):
        await service.redis_client.hset(f"{JOB_KEY_PREFIX}{job_id}", "created_at", created_at)

    download = await service.download(completed_job_id)
    status = await service.download("job-pending")
    deletion = await service.client.delete(f"{EXPORT_PATH}/{completed_job_id}")
    listing = await service.client.get(EXPORT_PATH)

    assert (download.status_code, status.status_code, deletion.status_code) == (404, 404, 404)
    assert (service.export_dir / f"{completed_job_id}.json").exists()
    assert listing.status_code == 200
    assert listing.json() == []


async def test_unknown_job_is_404(service):
    response = await service.download("does-not-exist")

    assert response.status_code == 404
    assert response.json() == {
        "type": "client_error",
        "errors": [
            {"code": "not_found", "detail": "Export job not found", "attr": None, "context": None}
        ],
    }


async def test_download_returns_410_once_the_file_was_swept(service):
    job_id = await service.export()
    (service.export_dir / f"{job_id}.json").unlink()

    response = await service.download(job_id)

    assert response.status_code == 410
    assert response.json() == {
        "type": "client_error",
        "errors": [
            {"code": "gone", "detail": "Export file has expired", "attr": None, "context": None}
        ],
    }


@pytest.mark.parametrize("method", ["GET", "DELETE"])
async def test_forged_file_path_in_redis_is_never_served_or_deleted(service, tmp_path, method):
    """Redis is reachable from the sandbox network, so the stored file_path is never
    trusted: the routes rebuild the path from the job id and format."""
    job_id = await service.export()
    secret_file = tmp_path.parent / "secret.txt"
    secret_file.write_text("do-not-touch")
    await service.redis_client.hset(f"{JOB_KEY_PREFIX}{job_id}", "file_path", str(secret_file))

    response = await service.client.request(method, f"{EXPORT_PATH}/{job_id}")

    assert response.status_code in (200, 204)
    assert b"do-not-touch" not in response.content
    assert secret_file.read_text() == "do-not-touch"


async def test_delete_removes_the_file_and_the_job(service):
    job_id = await service.export()

    response = await service.client.delete(f"{EXPORT_PATH}/{job_id}")

    assert response.status_code == 204
    assert not (service.export_dir / f"{job_id}.json").exists()
    assert (await service.download(job_id)).status_code == 404


async def test_conflicting_filters_and_query_is_rejected(service):
    response = await service.client.post(
        EXPORT_PATH,
        json={
            "format": "json",
            "filters": {"field": "status", "op": "equals", "value": "failed"},
            "query": "status=failed",
        },
    )

    assert response.status_code == 422


async def test_export_writes_dates_in_the_requested_time_zone(service):
    service.store([_event(event_time=datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc))])

    job_id = await service.export({"time_zone": "Europe/Kiev"})
    [row] = json.loads((await service.download(job_id)).content)

    assert row["event_time"] == "2026-07-01T15:00:00+03:00"


@pytest.mark.parametrize("time_zone", ["Mars/Base", "europe/kyiv", "../../etc/passwd"])
async def test_export_rejects_unknown_time_zone(service, time_zone):
    response = await service.client.post(
        EXPORT_PATH, json={"format": "csv", "time_zone": time_zone}
    )

    assert response.status_code == 422
    assert response.json()["type"] == "client_error"
    assert [error["attr"] for error in response.json()["errors"]] == ["time_zone"]
    assert (await service.client.get(EXPORT_PATH)).json() == []


async def test_user_actions_export_writes_dates_in_the_requested_time_zone(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "AUDITOR_EXPORT_DATA_DIR", str(tmp_path))
    app = FastAPI()
    app.include_router(build_export_router(USER_ACTIONS))
    action = UserActionEvent(
        id="ua-1",
        org_id=7,
        event_time=datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc),
        actor_user_id=42,
        actor_email="user@example.com",
        action=UserAction.CREATED,
    )
    app.state.repositories = {USER_ACTIONS.name: InMemoryFakeRepository([action])}
    redis_client = FakeAsyncRedis(decode_responses=True)
    app.state.export_job_service = ExportJobService(redis_client)
    export_path = f"/api/audit/{USER_ACTIONS.name}/export"
    headers = auth(AUDIT=None, USER_AUDIT=["export"])

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test", headers=headers
    ) as client:
        # Europe/Kiev, the zone's old name, is still accepted on this domain's request model.
        started = await client.post(export_path, json={"format": "json", "time_zone": "Europe/Kiev"})
        download = await client.get(f"{export_path}/{started.json()['job_id']}")
    await redis_client.aclose()

    assert download.status_code == 200
    [row] = json.loads(download.content)
    assert row["event_time"] == "2026-07-01T15:00:00+03:00"


async def test_job_list_shows_only_the_callers_jobs_and_no_internals(service):
    own_job_id = await service.export({"format": "csv"})
    await service.jobs.create_job(
        domain=SESSIONS.name, job_id="other-job", org_id=999, user_id=999,
        ttl_seconds=3600, format="json", org_created_at=ORG_CREATED_AT,
    )

    response = await service.client.get(EXPORT_PATH)

    assert response.status_code == 200
    (listed_job,) = response.json()
    assert set(listed_job) == {"job_id", "status", "format", "created_at", "expires_at", "truncated"}
    assert (listed_job["job_id"], listed_job["status"], listed_job["format"]) == (
        own_job_id, "completed", "csv",
    )
    assert listed_job["truncated"] is False
    assert str(service.export_dir) not in response.text


async def test_failed_export_is_a_500_without_the_exception_text(service):
    class ExplodingRepository:
        async def query(self, compiled_query, cursor=None, size=200):
            raise RuntimeError("secret internal detail /srv/path")

    service.app.state.repositories = {SESSIONS.name: ExplodingRepository()}

    download = await service.download(await service.export())

    assert download.status_code == 500
    assert download.json() == {
        "type": "server_error",
        "errors": [
            {"code": "export_failed", "detail": "Export job failed.", "attr": None, "context": None}
        ],
    }
    assert "secret internal detail" not in download.text
    listing = await service.client.get(EXPORT_PATH)
    assert listing.json()[0]["status"] == "failed"
    assert "secret internal detail" not in listing.text
