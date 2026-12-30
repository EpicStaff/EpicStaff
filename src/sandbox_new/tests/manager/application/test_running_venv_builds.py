"""The in-RAM record a stop uses to call off a venv build in progress."""

import asyncio

from manager.application.venv_builds import RunningVenvBuilds


async def test_a_stop_finds_nothing_when_no_build_runs():
    assert await RunningVenvBuilds().stop(7) is False


async def test_a_stop_cancels_the_build_and_waits_for_it_to_end():
    builds = RunningVenvBuilds()
    builds.begin(7)
    task = asyncio.create_task(asyncio.Event().wait())
    builds.attach(7, task)

    async def end_once_cancelled():
        try:
            await task
        except asyncio.CancelledError:
            builds.end(7)

    ending = asyncio.create_task(end_once_cancelled())

    assert await builds.stop(7) is True
    assert task.cancelled()
    await ending


async def test_a_build_stopped_before_it_got_its_task_is_cancelled_at_once():
    builds = RunningVenvBuilds()
    builds.begin(7)
    stopping = asyncio.create_task(builds.stop(7))
    await asyncio.sleep(0)
    task = asyncio.create_task(asyncio.Event().wait())

    builds.attach(7, task)
    await asyncio.sleep(0)

    assert task.cancelled()
    builds.end(7)
    assert await stopping is True
