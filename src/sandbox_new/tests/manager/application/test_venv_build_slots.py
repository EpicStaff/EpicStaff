"""How the scheduled builder shares venv builds between organizations."""

import asyncio

from manager.application.venv_build_slots import VenvBuildSlots
from manager.domain.models import Venv
from tests.builders import make_venv


class Gate:
    """A build that runs until the test lets it finish."""

    def __init__(self) -> None:
        self.started: list[int] = []
        self._release: dict[int, asyncio.Event] = {}

    async def build(self, venv: Venv) -> None:
        self.started.append(venv.id)
        await self._release.setdefault(venv.id, asyncio.Event()).wait()

    def finish(self, venv_id: int) -> None:
        self._release.setdefault(venv_id, asyncio.Event()).set()


async def settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def test_an_organization_builds_one_venv_at_a_time():
    gate = Gate()
    slots = VenvBuildSlots(limit=4)
    first = make_venv(id=1, scope="org-a")
    second = make_venv(id=2, scope="org-a")

    assert slots.try_start(first, gate.build) is True
    assert slots.try_start(second, gate.build) is False
    gate.finish(1)
    await settle()

    assert slots.try_start(second, gate.build) is True
    await settle()
    assert gate.started == [1, 2]
    await slots.close()


async def test_the_system_venvs_share_one_place_apart_from_the_organizations():
    gate = Gate()
    slots = VenvBuildSlots(limit=4)

    assert slots.try_start(make_venv(id=1, scope=None), gate.build) is True
    assert slots.try_start(make_venv(id=2, scope=None), gate.build) is False
    assert slots.try_start(make_venv(id=3, scope="org-a"), gate.build) is True
    await slots.close()


async def test_no_more_builds_run_than_the_limit():
    gate = Gate()
    slots = VenvBuildSlots(limit=2)

    started = [
        slots.try_start(make_venv(id=venv_id, scope=f"org-{venv_id}"), gate.build)
        for venv_id in (1, 2, 3)
    ]
    assert started == [True, True, False]

    gate.finish(1)
    await settle()
    assert slots.try_start(make_venv(id=3, scope="org-3"), gate.build) is True
    await slots.close()


async def test_a_venv_still_building_is_not_started_again_by_the_next_tick():
    gate = Gate()
    slots = VenvBuildSlots(limit=4)
    venv = make_venv(id=1, scope="org-a")
    slots.try_start(venv, gate.build)

    # A client moved it to another scope meanwhile; it is still the same build.
    moved = venv.model_copy(update={"scope": "org-b"})
    assert slots.try_start(moved, gate.build) is False
    await settle()
    assert gate.started == [1]
    await slots.close()


async def test_a_failed_build_frees_its_place():
    slots = VenvBuildSlots(limit=1)

    async def failing(venv: Venv) -> None:
        raise RuntimeError("uv crashed")

    slots.try_start(make_venv(id=1, scope="org-a"), failing)
    await settle()

    assert slots.try_start(make_venv(id=2, scope="org-a"), Gate().build) is True
    await slots.close()


async def test_closing_cancels_the_builds_still_running():
    cancelled = asyncio.Event()

    async def build(venv: Venv) -> None:
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    slots = VenvBuildSlots(limit=4)
    slots.try_start(make_venv(id=1, scope="org-a"), build)
    await settle()

    await slots.close()

    assert cancelled.is_set()
