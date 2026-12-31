import asyncio
import shutil
from pathlib import Path
from typing import cast

from manager import settings
from manager.application.orchestrators import (
    CustomLibraryReapOrchestrator,
    VenvBuildOrchestrator,
    WheelBuildOrchestrator,
)
from manager.application.ports import AbstractFileStorage
from manager.application.registry import ExecutionRegistry
from manager.application.venv_builds import RunningVenvBuilds
from manager.domain.enums import VenvStatus, WheelStatus
from manager.infrastructure.database.unit_of_work import PiccoloUnitOfWork
from manager.infrastructure.providers import UVProvider


async def build_declared_venv(file_storage: AbstractFileStorage, running_builds: RunningVenvBuilds):
    uow = PiccoloUnitOfWork()
    orchestrator = VenvBuildOrchestrator(
        uow, UVProvider(), file_storage, running_builds=running_builds
    )

    async with uow:
        venvs = await uow.venv_repo.list_by_status(VenvStatus.DECLARED, VenvStatus.WAITING)

    for venv in venvs:
        await orchestrator.build(venv)


async def remove_orphaned_venv(registry: ExecutionRegistry):
    """Delete the venv folders no venv refers to any more and no execution still runs in.

    A rebuilt venv gets a new hash and a deleted one has no row, so the old folder is an
    orphan; but a queued or running execution was handed that folder and keeps it until
    it finishes (`ExecutionRegistry.venv_hashes_in_use`).
    """
    uow = PiccoloUnitOfWork()
    venvs_dir = cast(Path, settings.VENVS_DIR)

    hash_to_venv_path_map: dict[str, Path] = {
        p.name.split("-")[-1]: p
        for p in venvs_dir.iterdir()
        if p.is_dir() and p.name.startswith("venv-")
    }
    hashes = set(hash_to_venv_path_map.keys())

    async with uow:
        venvs = await uow.venv_repo.list_by_hashes(hashes=hashes)
    db_hashes = {v.hash for v in venvs}

    orphaned_hashes = hashes - db_hashes - registry.venv_hashes_in_use()
    for hash in orphaned_hashes:
        path = hash_to_venv_path_map[hash]
        await asyncio.to_thread(shutil.rmtree, path)


# Registered by the startup hook, like every task here: these need the object store,
# and it is opened there.
async def build_declared_wheel(file_storage: AbstractFileStorage):
    """Build every custom-library source archive still waiting for a wheel.

    A build marks its wheel `processing` before it starts, so a tick that overlaps a
    long build does not pick the same one up twice.
    """
    uow = PiccoloUnitOfWork()
    orchestrator = WheelBuildOrchestrator(uow, file_storage, UVProvider())

    async with uow:
        wheels = await uow.wheel_repo.list_by_status(status=WheelStatus.DECLARED)

    for wheel in wheels:
        await orchestrator.build(wheel)


async def reap_deleted_custom_libraries(file_storage: AbstractFileStorage):
    """Delete the files and rows of the libraries and versions a client removed."""
    await CustomLibraryReapOrchestrator(PiccoloUnitOfWork(), file_storage).reap()
