"""The index run metrics: runs in progress, runs finished by outcome, and their duration."""

import asyncio
import inspect

import pytest
from infrastructure.task_register import TaskRegister
from presentation.monitoring.index_runs import ObservedIndexRun
from prometheus_client import REGISTRY

OUTCOMES = ("ok", "error", "cancelled")


def _value(name: str, **labels: str) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0


def _in_progress(strategy: str) -> float:
    return _value("epicstaff_knowledge_indexing_in_progress", strategy=strategy)


def _finished(strategy: str) -> dict[str, float]:
    return {
        outcome: _value(
            "epicstaff_knowledge_indexing_finished_total", strategy=strategy, outcome=outcome
        )
        for outcome in OUTCOMES
    }


def _timed(strategy: str) -> float:
    return _value("epicstaff_knowledge_indexing_duration_seconds_count", strategy=strategy)


def _added(before: dict[str, float], after: dict[str, float]) -> dict[str, float]:
    return {outcome: after[outcome] - before[outcome] for outcome in OUTCOMES}


async def test_a_run_counts_as_in_progress_only_while_it_runs():
    started, release = asyncio.Event(), asyncio.Event()

    async def run():
        started.set()
        await release.wait()

    in_progress_before = _in_progress("naive")
    task = asyncio.create_task(_await(ObservedIndexRun("naive", run())))
    await started.wait()
    in_progress_while_running = _in_progress("naive")
    release.set()
    await task

    assert in_progress_while_running == in_progress_before + 1
    assert _in_progress("naive") == in_progress_before


async def _await(run: ObservedIndexRun) -> None:
    await run


async def test_a_finished_run_is_counted_as_ok_under_its_strategy_with_its_duration():
    async def run():
        return None

    finished_before, timed_before = _finished("graph"), _timed("graph")
    other_strategy_before = _finished("naive")

    await ObservedIndexRun("graph", run())

    assert _added(finished_before, _finished("graph")) == {"ok": 1, "error": 0, "cancelled": 0}
    assert _timed("graph") == timed_before + 1
    assert _finished("naive") == other_strategy_before


async def test_a_failed_run_is_counted_as_error_and_still_raises():
    async def run():
        raise RuntimeError("the embedding provider refused")

    finished_before, in_progress_before = _finished("naive"), _in_progress("naive")

    with pytest.raises(RuntimeError):
        await ObservedIndexRun("naive", run())

    assert _added(finished_before, _finished("naive")) == {"ok": 0, "error": 1, "cancelled": 0}
    assert _in_progress("naive") == in_progress_before


async def test_a_cancelled_run_is_counted_as_cancelled():
    started = asyncio.Event()

    async def run():
        started.set()
        await asyncio.Event().wait()

    finished_before, in_progress_before = _finished("naive"), _in_progress("naive")
    task = asyncio.create_task(_await(ObservedIndexRun("naive", run())))
    await started.wait()

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert _added(finished_before, _finished("naive")) == {"ok": 0, "error": 0, "cancelled": 1}
    assert _in_progress("naive") == in_progress_before


async def test_a_run_dropped_before_it_started_is_closed_and_not_counted():
    async def run():
        return None

    wrapped = run()
    finished_before = _finished("naive")

    ObservedIndexRun("naive", wrapped).close()

    assert inspect.getcoroutinestate(wrapped) == inspect.CORO_CLOSED
    assert _finished("naive") == finished_before


async def test_the_task_register_runs_an_observed_run_like_any_other_work():
    async def run():
        return None

    finished_before = _finished("naive")

    await TaskRegister().start("rag:naive:1:index", ObservedIndexRun("naive", run()))

    assert _added(finished_before, _finished("naive")) == {"ok": 1, "error": 0, "cancelled": 0}
