"""The scheduled task that starts the builds of declared and waiting venvs."""

import asyncio

import pytest

from manager.application.venv_build_slots import VenvBuildSlots
from manager.application.venv_builds import RunningVenvBuilds
from manager.domain.enums import VenvStatus
from manager.presentation import tasks
from tests.builders import make_library, make_venv


@pytest.fixture
def use_fakes(monkeypatch, uow, uv_provider):
    monkeypatch.setattr(tasks, "PiccoloUnitOfWork", lambda: uow)
    monkeypatch.setattr(tasks, "UVProvider", lambda: uv_provider)


async def wait_until(condition) -> None:
    for _ in range(100):
        if condition():
            return
        await asyncio.sleep(0.01)


async def test_a_hung_build_of_one_organization_leaves_another_organization_to_build(
    uow, uv_provider, venvs_dir, file_storage, use_fakes
):
    hung, other = uow.venv_repo.seed(
        make_venv(scope="org-a", libs=[make_library(name="never-ends")]),
        make_venv(scope="org-b", libs=[make_library(name="pandas")]),
    )
    original_apply = uv_provider.apply

    async def apply(venv_path, *libs, wheelhouse=None, offline=False):
        if libs[0].startswith("never-ends"):
            await asyncio.Event().wait()
        await original_apply(venv_path, *libs, wheelhouse=wheelhouse, offline=offline)

    uv_provider.apply = apply
    slots = VenvBuildSlots(limit=4)

    await asyncio.wait_for(
        tasks.build_declared_venv(file_storage, RunningVenvBuilds(), slots), timeout=5
    )
    await wait_until(lambda: uow.venv_repo.rows[other.id].status is VenvStatus.COMPLETED)

    assert uow.venv_repo.rows[other.id].status is VenvStatus.COMPLETED
    assert uow.venv_repo.rows[hung.id].status is VenvStatus.PROCESSING
    await slots.close()


async def test_a_declared_venv_is_started_before_a_waiting_one_of_its_organization(
    uow, uv_provider, venvs_dir, file_storage, use_fakes
):
    """A waiting venv only lets go once it finds its library still building; started
    first, it would keep its organization's declared venv out for the whole tick."""
    waiting, declared = uow.venv_repo.seed(
        make_venv(scope="org-a", status=VenvStatus.WAITING),
        make_venv(scope="org-a", status=VenvStatus.DECLARED),
    )
    slots = VenvBuildSlots(limit=4)

    await tasks.build_declared_venv(file_storage, RunningVenvBuilds(), slots)
    await wait_until(lambda: uow.venv_repo.rows[declared.id].status is VenvStatus.COMPLETED)

    assert uow.venv_repo.rows[declared.id].status is VenvStatus.COMPLETED
    assert uow.venv_repo.rows[waiting.id].status is VenvStatus.WAITING
    await slots.close()
