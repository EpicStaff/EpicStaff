"""The housekeeping task that deletes venv folders nothing refers to any more."""

import pytest

from manager.application.registry import ExecutionRegistry
from manager.presentation import tasks
from tests.builders import make_venv


@pytest.fixture
def use_fake_uow(monkeypatch, uow):
    monkeypatch.setattr(tasks, "PiccoloUnitOfWork", lambda: uow)


def _folder(venvs_dir, venv_hash):
    folder = venvs_dir / f"venv-{venv_hash}"
    (folder / "bin").mkdir(parents=True)
    return folder


async def test_a_folder_a_running_execution_uses_stays_though_no_venv_has_its_hash(
    venvs_dir, uow, use_fake_uow
):
    in_use = _folder(venvs_dir, "1old")
    orphan = _folder(venvs_dir, "2gone")
    kept = _folder(venvs_dir, "3live")
    uow.venv_repo.seed(make_venv(hash="3live"))
    registry = ExecutionRegistry()
    registry.reserve("exec-1")
    registry.mark_queued("exec-1", venv_hash="1old")

    await tasks.remove_orphaned_venv(registry)

    assert in_use.exists()
    assert kept.exists()
    assert not orphan.exists()


async def test_the_folder_goes_once_its_execution_finishes(venvs_dir, use_fake_uow):
    folder = _folder(venvs_dir, "1old")
    registry = ExecutionRegistry()
    registry.reserve("exec-1")
    registry.mark_queued("exec-1", venv_hash="1old")
    registry.finish("exec-1", ran=True)

    await tasks.remove_orphaned_venv(registry)

    assert not folder.exists()
