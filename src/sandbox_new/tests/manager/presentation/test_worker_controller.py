"""The internal seam the worker drives: pull a job, push a result, heartbeat.

Every route refuses anything without the internal bearer token -- a pull hands out job
payloads with plaintext secrets -- and carries the worker run's boot id. A pull settles
the past: jobs assigned under another boot id are failed with the fixed worker-lost text
before new work is handed out, a superseded boot id is never handed a job, and a pushed
result is accepted only for a job that is still assigned -- late and duplicate results
are dropped, never published twice. A heartbeat must carry the worker's guaranteed
slots, which intake counts free worker slots from.
"""

import asyncio
import time

import pytest
from common.contracts import ExecutionJobMessage
from common.failure_codes import SandboxFailureCode
from common.result_recipients import ResultRecipient
from litestar import status_codes
from prometheus_client import REGISTRY

from manager.presentation.rest.worker_controller import WorkerController

from manager.presentation.rest import worker_controller

AUTH = {"Authorization": "Bearer internal-test-token"}
PULL_HEADERS = {**AUTH, "X-Worker-Boot-Id": "boot-1"}


def beat(*execution_ids: str) -> dict:
    return {"execution_ids": list(execution_ids), "guaranteed_slots": 16}

JOB = ExecutionJobMessage(
    execution_id="exec-1",
    venv_hash="1abc",
    code="def main():\n    return 1",
    entrypoint="main",
    session_id=7,
    reply_to=ResultRecipient.CREW,
    timeout=10.0,
)


@pytest.fixture(autouse=True)
def quick_poll(monkeypatch):
    """Keep an empty long-poll from stalling the suite for its real 25 s."""
    monkeypatch.setattr(worker_controller, "LONG_POLL_SECONDS", 0.05)


def test_a_pull_without_the_token_is_refused(client, job_queue):
    job_queue.put_nowait(JOB)

    response = client.get("/worker/jobs", headers={"X-Worker-Boot-Id": "boot-1"})

    assert response.status_code == status_codes.HTTP_401_UNAUTHORIZED
    assert job_queue.qsize() == 1


def test_a_pull_with_a_wrong_token_is_refused(client, job_queue):
    job_queue.put_nowait(JOB)

    response = client.get(
        "/worker/jobs",
        headers={"Authorization": "Bearer wrong", "X-Worker-Boot-Id": "boot-1"},
    )

    assert response.status_code == status_codes.HTTP_401_UNAUTHORIZED
    assert job_queue.qsize() == 1


def test_a_pull_from_an_empty_queue_answers_204(client):
    response = client.get("/worker/jobs", headers=PULL_HEADERS)

    assert response.status_code == status_codes.HTTP_204_NO_CONTENT


def test_a_queued_job_is_handed_out_once_and_assigned(client, job_queue, registry):
    registry.reserve("exec-1")
    registry.mark_queued("exec-1")
    job_queue.put_nowait(JOB)

    response = client.get("/worker/jobs", headers=PULL_HEADERS)

    assert response.status_code == status_codes.HTTP_200_OK
    assert response.json()["execution_id"] == "exec-1"
    assert response.json()["secrets"] == {}
    assert job_queue.qsize() == 0
    # Assigned to boot-1: a pull from another boot id releases it, with its routing hints.
    assert registry.release_assignments_not_from("boot-2") == [("exec-1", 7, ResultRecipient.CREW)]


def test_a_pull_under_a_new_boot_id_fails_the_old_runs_jobs(client, registry, failure_sink):
    registry.reserve("exec-old")
    registry.mark_queued("exec-old")
    registry.mark_assigned(
        "exec-old", boot_id="boot-0", session_id=5, reply_to=ResultRecipient.CREW
    )

    response = client.get("/worker/jobs", headers=PULL_HEADERS)

    assert response.status_code == status_codes.HTTP_204_NO_CONTENT
    failure = failure_sink.failures[0]
    assert failure.execution_id == "exec-old"
    assert failure.session_id == 5
    assert failure.failure is SandboxFailureCode.WORKER_LOST
    assert failure.reply_to == ResultRecipient.CREW


def test_a_pull_under_the_same_boot_id_fails_nothing(client, registry, failure_sink):
    registry.reserve("exec-1")
    registry.mark_queued("exec-1")
    registry.mark_assigned("exec-1", boot_id="boot-1", reply_to=ResultRecipient.AGENT)

    response = client.get("/worker/jobs", headers=PULL_HEADERS)

    assert response.status_code == status_codes.HTTP_204_NO_CONTENT
    assert failure_sink.failures == []


def test_a_stale_boot_id_is_never_handed_a_job(client, job_queue):
    client.get("/worker/jobs", headers=PULL_HEADERS)
    client.get("/worker/jobs", headers={**AUTH, "X-Worker-Boot-Id": "boot-2"})
    job_queue.put_nowait(JOB)

    response = client.get("/worker/jobs", headers=PULL_HEADERS)

    assert response.status_code == status_codes.HTTP_204_NO_CONTENT
    assert job_queue.qsize() == 1


def test_a_pull_without_the_boot_id_header_is_a_400(client, job_queue):
    job_queue.put_nowait(JOB)

    response = client.get("/worker/jobs", headers=AUTH)

    assert response.status_code == status_codes.HTTP_400_BAD_REQUEST
    assert job_queue.qsize() == 1


def test_a_pushed_result_settles_the_assignment_and_lands_on_the_result_queue(
    client, result_queue, registry
):
    registry.reserve("exec-1")
    registry.mark_queued("exec-1")
    registry.mark_assigned("exec-1", boot_id="boot-1", reply_to=ResultRecipient.AGENT)

    response = client.post(
        "/worker/results",
        json={"execution_id": "exec-1", "reply_to": "agent", "stdout": "ok", "ran": True},
        headers=PULL_HEADERS,
    )

    assert response.status_code == status_codes.HTTP_202_ACCEPTED
    result = result_queue.get_nowait()
    assert result.execution_id == "exec-1"
    assert result.ran is True
    # Settled: a later boot change has nothing of this job to fail.
    assert registry.release_assignments_not_from("boot-2") == []


def _durations_observed() -> float:
    return REGISTRY.get_sample_value("epicstaff_sandbox_execution_duration_seconds_count") or 0


def test_a_pushed_result_times_the_execution(client, registry):
    registry.reserve("exec-1")
    registry.mark_queued("exec-1")
    registry.mark_assigned("exec-1", boot_id="boot-1", reply_to=ResultRecipient.AGENT)
    before = _durations_observed()

    body = {"execution_id": "exec-1", "reply_to": "agent", "ran": True}
    client.post("/worker/results", json=body, headers=PULL_HEADERS)
    client.post("/worker/results", json=body, headers=PULL_HEADERS)

    # The duplicate is dropped untimed.
    assert _durations_observed() == before + 1


def test_a_result_for_an_unassigned_execution_is_dropped(client, result_queue):
    response = client.post(
        "/worker/results",
        json={"execution_id": "exec-late", "reply_to": "agent", "stdout": "ok", "ran": True},
        headers=PULL_HEADERS,
    )

    assert response.status_code == status_codes.HTTP_202_ACCEPTED
    assert result_queue.qsize() == 0


def test_a_result_naming_no_known_service_is_refused(client, result_queue, registry):
    """The manager names the result channel after this value, so a worker cannot pick one."""
    registry.reserve("exec-1")
    registry.mark_queued("exec-1")
    registry.mark_assigned("exec-1", boot_id="boot-1", reply_to=ResultRecipient.AGENT)

    response = client.post(
        "/worker/results",
        json={"execution_id": "exec-1", "reply_to": "code_results:elsewhere", "ran": True},
        headers=PULL_HEADERS,
    )

    assert response.status_code == status_codes.HTTP_400_BAD_REQUEST
    assert result_queue.qsize() == 0


def test_a_duplicate_result_is_dropped(client, result_queue, registry):
    registry.reserve("exec-1")
    registry.mark_queued("exec-1")
    registry.mark_assigned("exec-1", boot_id="boot-1", reply_to=ResultRecipient.AGENT)
    body = {"execution_id": "exec-1", "stdout": "ok", "ran": True, "reply_to": "agent"}
    client.post("/worker/results", json=body, headers=PULL_HEADERS)

    client.post("/worker/results", json=body, headers=PULL_HEADERS)

    assert result_queue.qsize() == 1


def test_a_push_without_the_token_is_refused(client, result_queue):
    response = client.post(
        "/worker/results",
        json={"execution_id": "exec-1", "reply_to": "agent"},
        headers={"X-Worker-Boot-Id": "boot-1"},
    )

    assert response.status_code == status_codes.HTTP_401_UNAUTHORIZED
    assert result_queue.qsize() == 0


def test_a_heartbeat_without_the_token_is_refused(client):
    response = client.post("/worker/heartbeat", headers={"X-Worker-Boot-Id": "boot-1"})

    assert response.status_code == status_codes.HTTP_401_UNAUTHORIZED


def test_a_heartbeat_reporting_the_job_keeps_it_alive(client, registry, worker_contact, clock):
    registry.reserve("exec-1")
    registry.mark_queued("exec-1")
    registry.mark_assigned("exec-1", boot_id="boot-1", reply_to=ResultRecipient.AGENT)
    clock.advance(61.0)

    response = client.post(
        "/worker/heartbeat", json=beat("exec-1"), headers=PULL_HEADERS
    )

    assert response.status_code == status_codes.HTTP_204_NO_CONTENT
    assert worker_contact.boot_is_silent("boot-1", 60.0) is False


def test_a_heartbeat_missing_an_old_assignment_fails_it_as_lost(
    client, registry, clock, failure_sink
):
    """The pull response never reached the worker: the run keeps beating, so only its
    own report can reveal the job it never received."""
    registry.reserve("exec-lost")
    registry.mark_queued("exec-lost")
    registry.mark_assigned("exec-lost", boot_id="boot-1", session_id=5, reply_to=ResultRecipient.CREW)
    clock.advance(31.0)

    client.post("/worker/heartbeat", json=beat(), headers=PULL_HEADERS)
    assert failure_sink.failures == []  # one missed report is forgiven
    response = client.post(
        "/worker/heartbeat", json=beat(), headers=PULL_HEADERS
    )

    assert response.status_code == status_codes.HTTP_204_NO_CONTENT
    failure = failure_sink.failures[0]
    assert failure.execution_id == "exec-lost"
    assert failure.session_id == 5
    assert failure.failure is SandboxFailureCode.WORKER_LOST
    assert failure.reply_to == ResultRecipient.CREW


def test_a_heartbeat_missing_a_fresh_assignment_spares_it(client, registry, failure_sink):
    """A hand-off still in flight is not yet lost: the worker simply has not received
    the job it will report on its next beat."""
    registry.reserve("exec-new")
    registry.mark_queued("exec-new")
    registry.mark_assigned("exec-new", boot_id="boot-1", reply_to=ResultRecipient.AGENT)

    client.post("/worker/heartbeat", json=beat(), headers=PULL_HEADERS)

    assert failure_sink.failures == []
    assert registry.settle_assignment("exec-new") is True


def test_a_heartbeat_does_not_touch_other_boots_assignments(client, registry, clock, failure_sink):
    registry.reserve("exec-other")
    registry.mark_queued("exec-other")
    registry.mark_assigned("exec-other", boot_id="boot-9", reply_to=ResultRecipient.AGENT)
    clock.advance(31.0)

    client.post("/worker/heartbeat", json=beat(), headers=PULL_HEADERS)

    assert failure_sink.failures == []


def test_a_heartbeat_reports_the_guaranteed_slots_to_prometheus(client):
    client.post("/worker/heartbeat", json=beat(), headers=PULL_HEADERS)

    assert REGISTRY.get_sample_value("epicstaff_sandbox_worker_guaranteed_slots") == 16


def test_a_heartbeat_records_the_guaranteed_slots(client, worker_contact):
    assert worker_contact.guaranteed_slots is None

    response = client.post("/worker/heartbeat", json=beat(), headers=PULL_HEADERS)

    assert response.status_code == status_codes.HTTP_204_NO_CONTENT
    assert worker_contact.guaranteed_slots == 16


@pytest.mark.parametrize(
    "body",
    [{"execution_ids": []}, {"execution_ids": [], "guaranteed_slots": -1}],
    ids=["missing", "negative"],
)
def test_a_heartbeat_without_valid_guaranteed_slots_is_refused(client, worker_contact, body):
    response = client.post("/worker/heartbeat", json=body, headers=PULL_HEADERS)

    assert response.status_code == status_codes.HTTP_400_BAD_REQUEST
    assert worker_contact.guaranteed_slots is None


async def wait_until(check, *, timeout: float = 1.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if check():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("the expected state never arrived")


def call_pull(registry, worker_contact, job_queue, failure_sink, boot_id: str):
    """Invoke the pull handler directly: the test client serializes requests through a
    blocking portal, so overlapping a parked long-poll with observations needs the bare
    coroutine. Auth, DI and routing are pinned by the HTTP tests above."""
    handler = WorkerController.pull_job.fn
    controller = object.__new__(WorkerController)
    return handler(
        controller,
        execution_registry=registry,
        worker_contact=worker_contact,
        job_queue=job_queue,
        job_failure_sink=failure_sink,
        boot_id=boot_id,
    )


class ObservedQueue(asyncio.Queue):
    """A job queue that tells how many pulls are parked on it."""

    def __init__(self) -> None:
        super().__init__()
        self.parked = 0

    async def get(self):
        self.parked += 1
        try:
            return await super().get()
        finally:
            self.parked -= 1


async def test_a_boot_superseded_while_waiting_is_not_handed_the_job(
    registry, worker_contact, failure_sink, monkeypatch
):
    """The zombie window: boot-1's poll is already parked when boot-2 takes over, so the
    job boot-1 grabs goes back to the queue instead of being assigned to a dead run."""
    monkeypatch.setattr(worker_controller, "LONG_POLL_SECONDS", 1.0)
    job_queue = ObservedQueue()
    pull = asyncio.create_task(
        call_pull(registry, worker_contact, job_queue, failure_sink, "boot-1")
    )
    await wait_until(lambda: job_queue.parked == 1)

    assert worker_contact.accept_boot("boot-2") is True
    job_queue.put_nowait(JOB)
    response = await pull

    assert response.status_code == status_codes.HTTP_204_NO_CONTENT
    assert job_queue.qsize() == 1
    assert registry.release_assignments_not_from("boot-2") == []


def _queue_wait(sample: str) -> float:
    return REGISTRY.get_sample_value(f"epicstaff_sandbox_queue_wait_seconds_{sample}") or 0


def test_a_handed_out_job_adds_the_time_it_waited_in_the_queue(client, job_queue, registry):
    registry.reserve("exec-1")
    registry.mark_queued("exec-1")
    job_queue.put_nowait(JOB.model_copy(update={"queued_at": time.time() - 0.2}))
    count_before, sum_before = _queue_wait("count"), _queue_wait("sum")

    response = client.get("/worker/jobs", headers=PULL_HEADERS)

    assert response.status_code == status_codes.HTTP_200_OK
    assert _queue_wait("count") == count_before + 1
    assert _queue_wait("sum") - sum_before >= 0.2


def test_a_job_with_no_queue_time_adds_no_wait(client, job_queue, registry):
    registry.reserve("exec-1")
    registry.mark_queued("exec-1")
    job_queue.put_nowait(JOB)
    count_before = _queue_wait("count")

    response = client.get("/worker/jobs", headers=PULL_HEADERS)

    assert response.status_code == status_codes.HTTP_200_OK
    assert _queue_wait("count") == count_before


def test_an_empty_pull_adds_no_wait(client):
    count_before = _queue_wait("count")

    client.get("/worker/jobs", headers=PULL_HEADERS)

    assert _queue_wait("count") == count_before


def _worker_metric(name: str) -> float | None:
    return REGISTRY.get_sample_value(f"epicstaff_sandbox_worker_{name}")


def test_a_heartbeat_with_container_usage_puts_the_worker_on_the_managers_metrics(client):
    usage = {
        "container_cpu_seconds": 2.5,
        "container_memory_bytes": 1048576,
        "container_memory_limit_bytes": 2097152,
        "started_at": 1798448606.5,
    }

    response = client.post("/worker/heartbeat", json={**beat(), **usage}, headers=PULL_HEADERS)

    assert response.status_code == status_codes.HTTP_204_NO_CONTENT
    assert _worker_metric("container_cpu_seconds_total") == 2.5
    assert _worker_metric("container_memory_bytes") == 1048576
    assert _worker_metric("container_memory_limit_bytes") == 2097152
    assert _worker_metric("start_time_seconds") == 1798448606.5
    assert time.time() - _worker_metric("last_heartbeat_timestamp_seconds") < 5


def test_a_heartbeat_without_container_usage_is_accepted_and_reports_only_its_time(client):
    response = client.post("/worker/heartbeat", json=beat(), headers=PULL_HEADERS)

    assert response.status_code == status_codes.HTTP_204_NO_CONTENT
    assert _worker_metric("container_cpu_seconds_total") is None
    assert _worker_metric("container_memory_bytes") is None
    assert _worker_metric("container_memory_limit_bytes") is None
    assert _worker_metric("start_time_seconds") is None
    assert time.time() - _worker_metric("last_heartbeat_timestamp_seconds") < 5
