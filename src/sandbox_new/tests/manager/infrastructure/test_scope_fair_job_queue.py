"""Behavior of the manager's job queue -- organizations take turns.

One organization's backlog must not put every other organization's job behind all of
it: the worker's pulls take one job from each organization (scope) in turn, first in
first out within each, and jobs without a scope share one turn of their own. An
organization whose jobs all ran and that queues again joins at the back of the turn
order. The scope is the one the execution registry knew when the job was put, so a job
whose execution is forgotten while it waits is still handed out. It keeps the
``asyncio.Queue`` contract the worker controller and the worker-loss sweeper rely on,
including putting taken jobs back without losing each organization's order.
"""

import asyncio

import pytest

from common.contracts import ExecutionJobMessage
from common.result_recipients import ResultRecipient
from manager.application.registry import ExecutionRegistry
from manager.infrastructure.transport.scope_fair_job_queue import ScopeFairJobQueue


@pytest.fixture
def registry(clock) -> ExecutionRegistry:
    return ExecutionRegistry(clock=clock)


@pytest.fixture
def job_queue(registry) -> ScopeFairJobQueue:
    return ScopeFairJobQueue(registry.scope_of)


def put(job_queue: ScopeFairJobQueue, registry: ExecutionRegistry, execution_id: str, scope):
    registry.reserve(execution_id, scope=scope)
    registry.mark_queued(execution_id)
    job_queue.put_nowait(job(execution_id))


def job(execution_id: str) -> ExecutionJobMessage:
    return ExecutionJobMessage(
        execution_id=execution_id,
        venv_hash="1abc",
        code="",
        entrypoint="main",
        reply_to=ResultRecipient.AGENT,
    )


def drain(job_queue: ScopeFairJobQueue) -> list[str]:
    taken = []
    while True:
        try:
            taken.append(job_queue.get_nowait().execution_id)
        except asyncio.QueueEmpty:
            return taken


def test_a_backlog_of_one_organization_does_not_delay_the_others(job_queue, registry):
    for index in range(3):
        put(job_queue, registry, f"a-{index}", "org-a")
    put(job_queue, registry, "b-0", "org-b")
    put(job_queue, registry, "unscoped-0", None)
    put(job_queue, registry, "b-1", "org-b")
    put(job_queue, registry, "unscoped-1", None)

    assert job_queue.qsize() == 7
    assert drain(job_queue) == [
        "a-0", "b-0", "unscoped-0",
        "a-1", "b-1", "unscoped-1",
        "a-2",
    ]  # fmt: skip
    assert job_queue.empty()


def test_an_organization_that_queues_again_joins_at_the_back(job_queue, registry):
    put(job_queue, registry, "a-0", "org-a")
    put(job_queue, registry, "b-0", "org-b")
    put(job_queue, registry, "c-0", "org-c")
    assert job_queue.get_nowait().execution_id == "a-0"

    put(job_queue, registry, "a-1", "org-a")

    assert drain(job_queue) == ["b-0", "c-0", "a-1"]


def test_a_job_whose_execution_was_forgotten_while_waiting_is_still_handed_out(
    job_queue, registry
):
    put(job_queue, registry, "a-0", "org-a")
    put(job_queue, registry, "a-1", "org-a")
    put(job_queue, registry, "b-0", "org-b")

    registry.forget("a-0")
    registry.forget("a-1")

    assert drain(job_queue) == ["a-0", "b-0", "a-1"]


def test_jobs_taken_and_put_back_keep_each_organizations_order(job_queue, registry):
    """What the worker-loss sweeper does to expire overdue jobs."""
    for execution_id, scope in [
        ("a-0", "org-a"), ("a-1", "org-a"), ("a-2", "org-a"),
        ("b-0", "org-b"), ("b-1", "org-b"),
    ]:  # fmt: skip
        put(job_queue, registry, execution_id, scope)

    for execution_id in drain(job_queue):
        if execution_id != "a-1":
            job_queue.put_nowait(job(execution_id))

    taken = drain(job_queue)
    assert [execution_id for execution_id in taken if execution_id.startswith("a-")] == [
        "a-0",
        "a-2",
    ]
    assert [execution_id for execution_id in taken if execution_id.startswith("b-")] == [
        "b-0",
        "b-1",
    ]


def test_an_empty_queue_raises_queue_empty(job_queue):
    with pytest.raises(asyncio.QueueEmpty):
        job_queue.get_nowait()


async def test_a_waiting_pull_wakes_when_a_job_is_put(job_queue, registry):
    pull = asyncio.create_task(job_queue.get())
    await asyncio.sleep(0)
    assert not pull.done()

    put(job_queue, registry, "a-0", "org-a")

    taken = await asyncio.wait_for(pull, timeout=1)
    assert taken.execution_id == "a-0"
    assert job_queue.qsize() == 0
