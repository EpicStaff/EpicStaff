"""How many exports a user and an organization may have, unfinished and stored.

Runs the real routes and export writer for both audit domains over a fake Redis and
real files. The limits are written out as numbers: they are what was agreed, so a
changed constant has to fail here.
"""

import asyncio
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
import pytest_asyncio
from app.controllers.export_routes import build_export_router
from app.core import settings
from app.domains.sessions.domain import SESSIONS
from app.domains.user_actions.domain import USER_ACTIONS
from app.main import register_exception_handlers
from app.services import export_job_service, search_pipeline
from app.services.export_job_service import ExportJobService
from fakeredis import FakeAsyncRedis, FakeServer
from fakeredis.aioredis import FakeConnection
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from src.shared.audit.export_jobs import EXPIRY_ZSET_KEY, JOB_KEY_PREFIX
from src.shared.audit.token import AUDIT_TOKEN_ORG_CREATED_AT_CLAIM
from src.shared.models import SessionAuditEvent
from tests._auth import ORG_CREATED_AT, auth
from tests._fakes import InMemoryFakeRepository

pytestmark = pytest.mark.asyncio

USER = 42
ORG = 7
OTHER_ORG = 8
MINUTE = 60
HOUR = 60 * MINUTE


class HeldRepository:
    """Keeps every export that reaches its first search running until `release` is set."""

    def __init__(self, events=()):
        self.held = 0
        self.release = asyncio.Event()
        self._repository = InMemoryFakeRepository(list(events))

    async def query(self, query, cursor=None, size=50):
        self.held += 1
        await self.release.wait()
        return await self._repository.query(query, cursor, size)


class HourPerPageRepository(HeldRepository):
    """Takes an hour over each of the first three pages, then is held at the fourth."""

    def __init__(self, exports: "Exports", events):
        super().__init__(events)
        self._exports = exports
        self._searches = 0

    async def query(self, query, cursor=None, size=50):
        self._searches += 1
        if self._searches > 3:
            return await super().query(query, cursor, size)
        self._exports.now += HOUR
        return await self._repository.query(query, cursor, size)


class RepositoryDuringRedisOutage:
    """Takes Redis down at the second page's search and brings it back at the third's."""

    def __init__(self, redis_server: FakeServer, events):
        self._redis_server = redis_server
        self._repository = InMemoryFakeRepository(events)
        self._searches = 0

    async def query(self, query, cursor=None, size=50):
        self._searches += 1
        self._redis_server.connected = self._searches != 2
        return await self._repository.query(query, cursor, size)


class ExplodingRepository:
    async def query(self, query, cursor=None, size=50):
        raise RuntimeError("search failed")


class Exports:
    """Starts, finishes and inspects exports of any user, organization and domain."""

    def __init__(
        self,
        transport: ASGITransport,
        client: AsyncClient,
        export_dir,
        redis_server,
        redis_client,
        monkeypatch,
    ):
        self.transport = transport
        self._app = transport.app
        self._client = client
        self._export_dir = export_dir
        self.redis_server = redis_server
        self._redis = redis_client
        # Time moves only when a test says so: the system clock is too coarse to tell
        # which of two exports made right after each other is the older one.
        self.now = time.time()
        monkeypatch.setattr(export_job_service, "time", lambda: self.now)

    def search_with(self, repository) -> None:
        self._app.state.repositories = {
            SESSIONS.name: repository,
            USER_ACTIONS.name: repository,
        }

    async def request(
        self,
        method: str,
        job_id: str = "",
        *,
        user=USER,
        org=ORG,
        org_created_at=ORG_CREATED_AT,
        domain="sessions",
        json=None,
    ) -> Response:
        path = f"/api/audit/{domain}/export" + (f"/{job_id}" if job_id else "")
        headers = auth(
            user_id=user,
            org_id=org,
            USER_AUDIT=["read", "export"],
            **{AUDIT_TOKEN_ORG_CREATED_AT_CLAIM: org_created_at},
        )
        return await self._client.request(method, path, json=json, headers=headers)

    async def start(self, filters=None, **caller) -> Response:
        """Ask for an export; without a held repository it has finished on return."""
        return await self.request("POST", json={"format": "json", "filters": filters}, **caller)

    async def finish_one(self, **caller) -> str:
        """Run one export to its end, a minute after the previous one."""
        self.now += MINUTE
        response = await self.start(**caller)
        assert response.status_code == 200, response.text
        return response.json()["job_id"]

    async def leave_pending(
        self, *, user=USER, org=ORG, domain="sessions", job_id: str | None = None
    ) -> None:
        """Register an export that never finishes, as a killed auditor leaves it."""
        await self._app.state.export_job_service.create_job(
            domain=domain,
            job_id=job_id or str(uuid.uuid4()),
            org_id=org,
            user_id=user,
            ttl_seconds=24 * HOUR,
            format="json",
            org_created_at=ORG_CREATED_AT,
        )

    def before_record_removal(self, action) -> None:
        """Run `action` when a job's record is about to be removed, after all that came before."""
        job_service = self._app.state.export_job_service
        delete_job = job_service.delete_job

        async def act_then_delete(*args, **kwargs):
            await action()
            await delete_job(*args, **kwargs)

        job_service.delete_job = act_then_delete

    async def forge(self, job_id: str, /, **fields: str) -> None:
        """Overwrite the job's record, as anything on the sandbox network can."""
        await self._redis.hset(f"{JOB_KEY_PREFIX}{job_id}", mapping=fields)

    def block_file_removal(self, job_id: str) -> Path:
        """Put a directory in place of the job's file: unlinking one raises."""
        path = self._export_dir / f"{job_id}.json"
        path.unlink(missing_ok=True)
        path.mkdir()
        return path

    def files(self) -> set[str]:
        return {path.stem for path in self._export_dir.iterdir()}

    async def registered(self) -> set[str]:
        """The jobs the manager's sweep knows about: every registered one, of any owner."""
        return set(await self._redis.zrange(EXPIRY_ZSET_KEY, 0, -1))


@pytest_asyncio.fixture
async def exports(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "AUDITOR_EXPORT_DATA_DIR", str(tmp_path))
    app = FastAPI()
    app.include_router(build_export_router(SESSIONS))
    app.include_router(build_export_router(USER_ACTIONS))
    register_exception_handlers(app)
    redis_server = FakeServer()
    redis_client = FakeAsyncRedis(server=redis_server, decode_responses=True)
    app.state.export_job_service = ExportJobService(redis_client)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        service = Exports(transport, client, tmp_path, redis_server, redis_client, monkeypatch)
        service.search_with(InMemoryFakeRepository([]))
        yield service
    await redis_client.aclose()


@pytest.fixture
def redis_round_trips(monkeypatch):
    """Lets other requests run while a Redis reply is awaited, as over a real network.

    The fake answers without ever yielding, so requests started together would run one
    after another and a check followed by a separate write would look safe.
    """
    read_response = FakeConnection.read_response

    async def read_after_yielding(self, *args, **kwargs):
        await asyncio.sleep(0)
        return await read_response(self, *args, **kwargs)

    monkeypatch.setattr(FakeConnection, "read_response", read_after_yielding)


async def _wait_until(condition) -> None:
    async with asyncio.timeout(20):
        while not condition():
            await asyncio.sleep(0.01)


def _events(count: int) -> list[SessionAuditEvent]:
    return [
        SessionAuditEvent(
            id=f"evt-{number}",
            session_id=1,
            kind="event",
            event_time=datetime.now(timezone.utc),
            org_id=ORG,
        )
        for number in range(count)
    ]


def _assert_too_many_jobs(response: Response) -> None:
    assert response.status_code == 429, response.text
    body = response.json()
    assert body["type"] == "client_error"
    [error] = body["errors"]
    assert (error["code"], error["attr"], error["context"]) == ("too_many_jobs", None, None)


@pytest.mark.parametrize(
    "unfinished",
    [
        [(USER, "sessions")] * 3,
        [(USER, "sessions")] * 2 + [(USER, "user_actions")],
        # Ten in the organization, none of them the caller's.
        [(user, "sessions") for user in (101, 102, 103)] * 3 + [(104, "sessions")],
    ],
    ids=["user", "user-across-both-domains", "organization"],
)
async def test_export_over_an_unfinished_limit_is_refused_and_leaves_nothing(exports, unfinished):
    for user, domain in unfinished:
        await exports.leave_pending(user=user, domain=domain)
    registered_before = await exports.registered()

    response = await exports.start()

    _assert_too_many_jobs(response)
    assert await exports.registered() == registered_before
    assert exports.files() == set()


@pytest.mark.parametrize(
    ("users", "accepted"),
    [([USER] * 5, 3), (list(range(101, 114)), 10)],
    ids=["one-user", "one-organization"],
)
async def test_simultaneous_requests_cannot_pass_an_unfinished_limit(
    exports, redis_round_trips, users, accepted
):
    repository = HeldRepository()
    exports.search_with(repository)

    requests = [asyncio.create_task(exports.start(user=user)) for user in users]
    # An accepted export answers here only once it is finished, so hold them all until
    # every request is either refused or running.
    await _wait_until(
        lambda: repository.held + sum(request.done() for request in requests) == len(requests)
    )
    repository.release.set()
    responses = await asyncio.gather(*requests)

    assert sorted(response.status_code for response in responses) == (
        [200] * accepted + [429] * (len(users) - accepted)
    )
    assert len(exports.files()) == accepted


async def test_organization_at_its_unfinished_limit_does_not_affect_another(exports):
    for user in [USER, 102, 103] * 3 + [104]:
        await exports.leave_pending(user=user)

    _assert_too_many_jobs(await exports.start(org=ORG))
    assert (await exports.start(org=OTHER_ORG)).status_code == 200


async def _fail_one(exports: Exports) -> None:
    exports.search_with(ExplodingRepository())
    job_id = await exports.finish_one()
    assert (await exports.request("GET", job_id)).status_code == 500
    exports.search_with(InMemoryFakeRepository([]))


async def _leave_one_cut_off_with_an_undeletable_file(exports: Exports) -> None:
    await exports.leave_pending(job_id="cut-off")
    exports.block_file_removal("cut-off")
    exports.now += 2 * HOUR + MINUTE


@pytest.mark.parametrize(
    "add_uncounted",
    [_fail_one, _leave_one_cut_off_with_an_undeletable_file],
    ids=["failed", "cut-off-with-an-undeletable-file"],
)
async def test_failed_and_abandoned_exports_are_not_unfinished(exports, add_uncounted):
    await add_uncounted(exports)
    await exports.leave_pending()
    await exports.leave_pending()

    assert (await exports.start()).status_code == 200

    await exports.leave_pending()
    _assert_too_many_jobs(await exports.start())


async def test_export_running_for_over_two_hours_still_counts(exports, monkeypatch):
    monkeypatch.setattr(search_pipeline, "SCAN_PAGE_SIZE", 1)
    repository = HourPerPageRepository(exports, _events(4))
    exports.search_with(repository)
    export = asyncio.create_task(exports.start())
    await _wait_until(lambda: repository.held)
    [running] = await exports.registered()
    exports.search_with(InMemoryFakeRepository([]))
    await exports.leave_pending()
    await exports.leave_pending()

    _assert_too_many_jobs(await exports.start())

    assert exports.files() == {running}
    repository.release.set()
    assert (await export).status_code == 200


async def test_next_export_first_removes_those_cut_off_over_two_hours_ago(exports, tmp_path):
    for job_id, user, org in (
        ("own-cut-off", USER, ORG),
        ("colleagues-cut-off", 101, ORG),
        ("other-organizations-cut-off", USER, OTHER_ORG),
    ):
        await exports.leave_pending(job_id=job_id, user=user, org=org)
        (tmp_path / f"{job_id}.json").write_text("[")
    cut_off = exports.files()
    exports.now += HOUR
    # With the user's cut-off export these two fill the user's three slots.
    await exports.leave_pending(job_id="pending")
    repository = HeldRepository()
    exports.search_with(repository)
    running_export = asyncio.create_task(exports.start())
    await _wait_until(lambda: repository.held)
    [running] = exports.files() - cut_off
    exports.now += HOUR + MINUTE

    next_export = asyncio.create_task(exports.start())
    await _wait_until(lambda: repository.held == 2 or next_export.done())
    files_while_it_runs = exports.files()
    registered_while_it_runs = await exports.registered()
    repository.release.set()
    await running_export
    response = await next_export

    assert response.status_code == 200, response.text
    kept = {running, response.json()["job_id"], "other-organizations-cut-off"}
    assert files_while_it_runs == kept
    assert registered_while_it_runs == kept | {"pending"}


async def test_pending_exports_of_a_deleted_organization_do_not_count(exports):
    """The organization's id was reused, so the old one's jobs are in the same index."""
    organization_created_at = exports.now - 30 * MINUTE
    # An hour ago: before the organization, but not old enough to count as abandoned.
    exports.now -= HOUR
    for user in [USER, 102, 103] * 3 + [104]:
        await exports.leave_pending(user=user)
    exports.now += HOUR

    response = await exports.start(org_created_at=organization_created_at)

    assert response.status_code == 200, response.text


@pytest.mark.parametrize("created_at", ["not-a-number", "9999999999"], ids=["text", "far-future"])
async def test_malformed_pending_exports_do_not_block_the_organization(exports, created_at):
    for user in [USER, 102, 103] * 3 + [104]:
        await exports.leave_pending(user=user)
    for job_id in await exports.registered():
        await exports.forge(job_id, created_at=created_at)

    assert (await exports.start()).status_code == 200


@pytest.mark.parametrize(
    "filters",
    [None, {"field": "duration", "op": "gt", "value": 5}],
    ids=["every-event-matches", "duration-filter-matches-nothing"],
)
async def test_deleting_a_pending_export_stops_it_and_leaves_no_file(
    exports, monkeypatch, filters
):
    page_count = 20
    monkeypatch.setattr(search_pipeline, "SCAN_PAGE_SIZE", 1)
    repository = HeldRepository(_events(page_count))
    exports.search_with(repository)
    export = asyncio.create_task(exports.start(filters=filters))
    await _wait_until(lambda: repository.held)
    [job_id] = await exports.registered()
    assert exports.files() == {job_id}

    assert (await exports.request("DELETE", job_id)).status_code == 204
    repository.release.set()
    await export

    # Every search counts here, so a scan that went on to the end made at least one per page.
    assert repository.held < page_count
    assert exports.files() == set()
    assert await exports.registered() == set()


async def test_deleting_an_export_that_completes_meanwhile_leaves_no_file(exports):
    """The route read the job as pending, so nothing in what it read says there is a file."""
    repository = HeldRepository()
    exports.search_with(repository)
    export = asyncio.create_task(exports.start())
    await _wait_until(lambda: repository.held)
    [job_id] = await exports.registered()
    files_once_completed = set()

    async def complete_the_export():
        repository.release.set()
        await export
        files_once_completed.update(exports.files())

    exports.before_record_removal(complete_the_export)

    assert (await exports.request("DELETE", job_id)).status_code == 204

    assert files_once_completed == {job_id}
    assert exports.files() == set()
    assert await exports.registered() == set()
    assert (await exports.request("GET", job_id)).status_code == 404


async def test_redis_outage_between_pages_does_not_end_a_running_export(exports, monkeypatch):
    monkeypatch.setattr(search_pipeline, "SCAN_PAGE_SIZE", 1)
    exports.search_with(RepositoryDuringRedisOutage(exports.redis_server, _events(4)))

    job_id = await exports.finish_one()

    download = await exports.request("GET", job_id)
    assert download.status_code == 200, download.text
    assert {row["id"] for row in download.json()} == {"evt-0", "evt-1", "evt-2", "evt-3"}


@pytest.mark.parametrize("oldest_domain", ["sessions", "user_actions"])
async def test_eleventh_stored_export_of_a_user_replaces_their_oldest(exports, oldest_domain):
    # Older than anything of the user's in this organization, and not theirs to lose here.
    bystanders = {
        await exports.finish_one(user=101),
        await exports.finish_one(org=OTHER_ORG),
    }
    oldest = await exports.finish_one(domain=oldest_domain)
    kept = {await exports.finish_one() for _ in range(9)}
    assert exports.files() == bystanders | {oldest} | kept

    newest = await exports.finish_one()

    assert exports.files() == bystanders | kept | {newest}
    assert await exports.registered() == bystanders | kept | {newest}
    assert (await exports.request("GET", oldest, domain=oldest_domain)).status_code == 404


async def test_thirty_first_stored_export_of_an_organization_replaces_its_oldest(exports):
    other_organization = await exports.finish_one(org=OTHER_ORG)
    oldest = await exports.finish_one(user=101)
    kept = {await exports.finish_one(user=101) for _ in range(9)}
    kept |= {await exports.finish_one(user=user) for user in (102, 103) for _ in range(10)}
    assert exports.files() == {other_organization, oldest} | kept

    newest = await exports.finish_one(user=USER)

    assert exports.files() == {other_organization, newest} | kept
    assert await exports.registered() == {other_organization, newest} | kept
    assert (await exports.request("GET", oldest, user=101)).status_code == 404


async def _delete_one(exports: Exports) -> None:
    job_id = await exports.finish_one()
    assert (await exports.request("DELETE", job_id)).status_code == 204


@pytest.mark.parametrize("add_uncounted", [_fail_one, _delete_one], ids=["failed", "deleted"])
async def test_failed_and_deleted_exports_take_no_stored_slot(exports, add_uncounted):
    oldest = await exports.finish_one()
    kept = {await exports.finish_one() for _ in range(8)}
    await add_uncounted(exports)

    kept.add(await exports.finish_one())
    assert exports.files() == {oldest} | kept

    kept.add(await exports.finish_one())
    assert exports.files() == kept


async def test_export_that_started_first_but_finished_last_is_the_newest(exports):
    repository = HeldRepository()
    exports.search_with(repository)
    long_export = asyncio.create_task(exports.start())
    await _wait_until(lambda: repository.held)
    exports.search_with(InMemoryFakeRepository([]))
    first_finished = await exports.finish_one()
    kept = {await exports.finish_one() for _ in range(9)}

    exports.now += MINUTE
    repository.release.set()
    long_job_id = (await long_export).json()["job_id"]

    assert first_finished not in exports.files()
    assert exports.files() == kept | {long_job_id}


async def test_forged_records_cannot_delete_a_file_outside_the_export_folder(exports, tmp_path):
    outside_file = tmp_path.parent / f"{tmp_path.name}-outside.json"
    outside_file.write_text("keep me")
    escaping_job_id = f"../{outside_file.stem}"
    oldest = await exports.finish_one()
    await exports.forge(oldest, file_path=str(outside_file), job_id=escaping_job_id)
    # This one's id itself leads outside, wherever it is read from.
    exports.now += MINUTE
    await exports.leave_pending(job_id=escaping_job_id)
    await exports.forge(escaping_job_id, status="completed")

    kept = {await exports.finish_one() for _ in range(10)}

    assert outside_file.exists()
    assert exports.files() == kept


async def test_deleting_an_export_whose_file_cannot_be_deleted_can_be_retried(
    exports, monkeypatch
):
    # Answer the error as the server does, instead of raising it here.
    monkeypatch.setattr(exports.transport, "raise_app_exceptions", False)
    job_id = await exports.finish_one()
    blocked_file = exports.block_file_removal(job_id)

    assert (await exports.request("DELETE", job_id)).status_code == 500
    assert await exports.registered() == {job_id}

    blocked_file.rmdir()
    assert (await exports.request("DELETE", job_id)).status_code == 204
    assert await exports.registered() == set()


async def test_export_stays_completed_when_an_older_one_cannot_be_deleted(exports):
    oldest = await exports.finish_one()
    exports.block_file_removal(oldest)
    for _ in range(9):
        await exports.finish_one()

    newest = await exports.finish_one()

    download = await exports.request("GET", newest)
    assert (download.status_code, download.json()) == (200, [])
    # Its record stays too, so the next export or the manager's sweep tries again.
    assert oldest in await exports.registered()
