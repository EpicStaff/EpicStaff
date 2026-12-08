"""Behavior of the execution pipeline and the context it threads through.

The contract that matters: the pipeline never raises. A failing step becomes a failed
outcome on the context, so the worker returns an error instead of going down.
"""

import pytest
from loguru import logger

from worker.application.context import ExecutionContext
from worker.application.pipeline import Pipeline
from common.failure_codes import SandboxFailureCode
from tests.builders import make_context, make_worker_job


def record(name: str, seen: list[str]):
    async def step(context: ExecutionContext) -> None:
        seen.append(name)

    return step


async def complete_step(context: ExecutionContext) -> None:
    context.returncode = 0
    context.complete()


async def raising_step(context: ExecutionContext) -> None:
    raise RuntimeError("step blew up at /srv/executions/exec-1")


@pytest.fixture
def logged():
    lines: list[str] = []
    sink_id = logger.add(lines.append, level="DEBUG")
    yield lines
    logger.remove(sink_id)


async def test_steps_run_in_registration_order():
    seen: list[str] = []
    pipeline = Pipeline().register(record("a", seen)).register(record("b", seen))
    pipeline.register(complete_step)

    await pipeline.run(make_context())

    assert seen == ["a", "b"]


async def test_a_completed_context_stops_the_remaining_steps():
    seen: list[str] = []
    pipeline = Pipeline().register(complete_step).register(record("after", seen))

    context = await pipeline.run(make_context())

    assert seen == []
    assert context.returncode == 0


async def test_a_raising_step_becomes_a_server_error_and_its_text_goes_to_the_log(logged):
    seen: list[str] = []
    pipeline = Pipeline().register(raising_step).register(record("after", seen))

    context = await pipeline.run(make_context())

    assert seen == []
    assert context.completed is True
    assert context.returncode == 1
    assert context.failure is SandboxFailureCode.SERVER_ERROR
    assert context.stderr == ""
    assert "step blew up at /srv/executions/exec-1" in "".join(logged)


async def test_a_pipeline_that_produces_no_result_fails_the_run():
    seen: list[str] = []
    context = await Pipeline().register(record("a", seen)).run(make_context())

    assert seen == ["a"]
    assert context.completed is True
    assert context.returncode == 1
    assert context.failure is SandboxFailureCode.SERVER_ERROR


async def test_an_empty_pipeline_fails_the_run():
    context = await Pipeline().run(make_context())

    assert context.returncode == 1
    assert context.failure is SandboxFailureCode.SERVER_ERROR


def test_fail_records_the_failure_and_leaves_the_childs_stderr_as_it_was():
    context = make_context(stderr="child wrote this")

    context.fail(SandboxFailureCode.VENV_MISSING)

    assert context.failure is SandboxFailureCode.VENV_MISSING
    assert context.stderr == "child wrote this"
    assert context.completed is True


def test_fail_accepts_a_custom_return_code():
    context = make_context()

    context.fail(SandboxFailureCode.SERVER_ERROR, returncode=124)

    assert context.returncode == 124
    assert context.completed is True


def test_complete_does_not_invent_a_return_code():
    context = ExecutionContext(job=make_worker_job())

    context.complete()

    assert context.completed is True
    assert context.returncode is None
