"""One run per key at a time: a new run waits until every earlier run of its key has ended.

The first runs below are plain coroutines: cancelled, they run their teardown under
`asyncio.shield` and then re-raise. The last ones are real orchestrators. A run's teardown is held open by an event, so a
test can see what happens while it is still going on. The tasks are real asyncio tasks.
"""

import asyncio
import gc
import warnings
import weakref

import pytest
from infrastructure.task_register import TaskRegister
from tests.fakes.orchestrator import HeldTeardownOrchestrator

KEY = "rag:graph:1:index"
OTHER_KEY = "rag:graph:2:index"
_RUNS: list["_Run"] = []


async def _let_the_loop_run() -> None:
    """Give every ready task many steps, so one that could start has started."""
    for _ in range(20):
        await asyncio.sleep(0)


class _Run:
    """An index run: works until cancelled or finished, then tears down like an orchestrator."""

    def __init__(self, name: str, log: list[str], *, teardown_error: Exception | None = None):
        self.name = name
        self.log = log
        self.started = asyncio.Event()
        self.teardown_started = asyncio.Event()
        self.release_teardown = asyncio.Event()
        self.finish = asyncio.Event()
        self._teardown_error = teardown_error
        _RUNS.append(self)

    async def work(self) -> str:
        self.log.append(f"{self.name} started")
        self.started.set()
        try:
            await self.finish.wait()
        except asyncio.CancelledError:
            await asyncio.shield(self._teardown())
            raise
        return f"{self.name} result"

    async def _teardown(self) -> None:
        self.log.append(f"{self.name} teardown started")
        self.teardown_started.set()
        await self.release_teardown.wait()
        self.log.append(f"{self.name} teardown finished")
        if self._teardown_error is not None:
            raise self._teardown_error


async def _wait_for(event: asyncio.Event) -> None:
    async with asyncio.timeout(2):
        await event.wait()


@pytest.fixture(autouse=True)
async def _release_every_run():
    """A failed test leaves runs open; release them so the loop closes."""
    yield
    for run in _RUNS:
        run.finish.set()
        run.release_teardown.set()
    _RUNS.clear()
    await _let_the_loop_run()


async def _end(*tasks: asyncio.Task) -> None:
    async with asyncio.timeout(2):
        await asyncio.gather(*tasks, return_exceptions=True)


async def test_a_new_run_starts_only_after_the_previous_run_has_torn_down():
    log: list[str] = []
    register = TaskRegister()
    first, second = _Run("first", log), _Run("second", log)
    first_task = register.start(KEY, first.work())
    await _wait_for(first.started)

    second_task = register.start(KEY, second.work())
    await _wait_for(first.teardown_started)
    await _let_the_loop_run()

    # The first run is cancelled once: a second cancel would end it in the middle of its teardown.
    assert not first_task.done()
    assert not second.started.is_set()

    first.release_teardown.set()
    await _wait_for(second.started)
    assert log == ["first started", "first teardown started", "first teardown finished", "second started"]
    assert first_task.cancelled()

    second.finish.set()
    async with asyncio.timeout(2):
        assert await second_task == "second result"


async def test_a_run_superseded_while_it_waits_never_runs_and_the_next_one_still_waits():
    log: list[str] = []
    register = TaskRegister()
    first, second, third = _Run("first", log), _Run("second", log), _Run("third", log)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        first_task = register.start(KEY, first.work())
        await _wait_for(first.started)
        register.start(KEY, second.work())
        await _wait_for(first.teardown_started)
        await _let_the_loop_run()

        third_task = register.start(KEY, third.work())
        await _let_the_loop_run()

        assert not first_task.done()
        assert not third.started.is_set()

        first.release_teardown.set()
        await _wait_for(third.started)
        third.finish.set()
        await _end(first_task, third_task)
        gc.collect()

    assert log == ["first started", "first teardown started", "first teardown finished", "third started"]
    never_awaited = [warning for warning in caught if "never awaited" in str(warning.message)]
    assert never_awaited == []


async def test_a_run_cancelled_before_its_first_step_does_not_let_the_next_one_start_early():
    log: list[str] = []
    register = TaskRegister()
    first, second, third = _Run("first", log), _Run("second", log), _Run("third", log)
    first_task = register.start(KEY, first.work())
    await _wait_for(first.started)

    # The second run is superseded before the loop ever runs it.
    register.start(KEY, second.work())
    third_task = register.start(KEY, third.work())
    await _wait_for(first.teardown_started)
    await _let_the_loop_run()

    assert not third.started.is_set()

    first.release_teardown.set()
    await _wait_for(third.started)
    assert log == ["first started", "first teardown started", "first teardown finished", "third started"]

    third.finish.set()
    await _end(first_task, third_task)


async def test_cancel_of_a_run_already_tearing_down_reports_it_and_lets_the_teardown_finish():
    log: list[str] = []
    register = TaskRegister()
    first, second = _Run("first", log), _Run("second", log)
    first_task = register.start(KEY, first.work())
    await _wait_for(first.started)

    assert register.cancel(KEY) is True
    await _wait_for(first.teardown_started)
    assert register.cancel(KEY) is True
    # A run started now must also leave the teardown alone and wait for it.
    second_task = register.start(KEY, second.work())
    await _let_the_loop_run()

    assert not first_task.done()
    assert not second.started.is_set()

    first.release_teardown.set()
    await _wait_for(second.started)
    assert log == ["first started", "first teardown started", "first teardown finished", "second started"]

    second.finish.set()
    await _end(first_task, second_task)


async def test_cancel_reports_false_when_no_run_of_the_key_is_going_on():
    log: list[str] = []
    register = TaskRegister()
    finished = _Run("finished", log)
    finished.finish.set()
    await _end(register.start(KEY, finished.work()))

    assert register.cancel(KEY) is False
    assert register.cancel(OTHER_KEY) is False


async def test_the_register_keeps_no_finished_run():
    log: list[str] = []
    register = TaskRegister()
    first, second = _Run("first", log), _Run("second", log)
    first_task = register.start(KEY, first.work())
    await _wait_for(first.started)
    second_task = register.start(KEY, second.work())
    first.release_teardown.set()
    await _wait_for(second.started)
    second.finish.set()
    async with asyncio.timeout(2):
        await second_task
    assert first_task.done()

    # Awaited one by one: `gather` would keep its own list of the tasks.
    finished_runs = [weakref.ref(first_task), weakref.ref(second_task)]
    del first_task, second_task
    # The loop step that woke this test still holds the task that woke it.
    await _let_the_loop_run()
    gc.collect()

    assert [run() for run in finished_runs] == [None, None]


async def test_runs_of_different_keys_do_not_wait_for_each_other():
    log: list[str] = []
    register = TaskRegister()
    first, second, other = _Run("first", log), _Run("second", log), _Run("other", log)
    first_task = register.start(KEY, first.work())
    await _wait_for(first.started)
    second_task = register.start(KEY, second.work())
    await _wait_for(first.teardown_started)

    other_task = register.start(OTHER_KEY, other.work())
    await _wait_for(other.started)

    assert not second.started.is_set()

    first.release_teardown.set()
    second.finish.set()
    other.finish.set()
    await _end(first_task, second_task, other_task)


async def test_a_previous_run_that_failed_in_its_teardown_neither_blocks_nor_fails_the_next():
    log: list[str] = []
    register = TaskRegister()
    first = _Run("first", log, teardown_error=RuntimeError("teardown failed"))
    second = _Run("second", log)
    first_task = register.start(KEY, first.work())
    await _wait_for(first.started)
    second_task = register.start(KEY, second.work())
    await _wait_for(first.teardown_started)

    first.release_teardown.set()
    await _wait_for(second.started)
    second.finish.set()

    async with asyncio.timeout(2):
        assert await second_task == "second result"
    assert isinstance(first_task.exception(), RuntimeError)


# The runs below are real orchestrators: their task ends only after their teardown.


@pytest.fixture(autouse=True)
async def _release_held_orchestrators():
    yield
    HeldTeardownOrchestrator.release_all()
    await _let_the_loop_run()


async def test_a_new_run_waits_for_the_on_error_of_a_failed_orchestrator_run():
    log: list[str] = []
    register = TaskRegister()
    first = HeldTeardownOrchestrator("first", log, work_error=RuntimeError("work failed"))
    second = HeldTeardownOrchestrator("second", log)
    first_task = register.start(KEY, first.execute("index"))
    await _wait_for(first.teardown_started)

    second_task = register.start(KEY, second.execute("index"))
    await _let_the_loop_run()

    assert not first_task.done()
    assert not second.started.is_set()

    first.release_teardown.set()
    await _wait_for(second.started)
    assert log == ["first started", "first teardown started", "first teardown ended", "second started"]
    assert first_task.cancelled()

    second.finish.set()
    async with asyncio.timeout(2):
        assert await second_task == "second result"


async def test_cancel_of_a_failed_orchestrator_run_lets_its_on_error_end_first():
    log: list[str] = []
    register = TaskRegister()
    first = HeldTeardownOrchestrator("first", log, work_error=RuntimeError("work failed"))
    first_task = register.start(KEY, first.execute("index"))
    await _wait_for(first.teardown_started)

    assert register.cancel(KEY) is True
    await _let_the_loop_run()

    assert not first_task.done()

    first.release_teardown.set()
    await _end(first_task)
    assert first_task.cancelled()
    assert log == ["first started", "first teardown started", "first teardown ended"]
