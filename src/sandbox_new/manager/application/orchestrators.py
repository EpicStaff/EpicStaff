import asyncio
import builtins
import hashlib
import io
import os
import shutil
import tarfile
import tempfile
import time
import zipfile
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Any

from common.failure_codes import SandboxFailureCode
from common.result_recipients import ResultRecipient
from foundation.cryptographer import AbstractCryptographer, CryptographerError
from litestar.datastructures import UploadFile
from loguru import logger
from packaging.utils import InvalidWheelFilename, parse_wheel_filename
from src.shared.bench_log import BENCH_LEVEL

from manager import settings
from manager.application.holding import JobHoldingRegistry
from manager.application.intake import IntakeGate
from manager.application.ports import (
    AbstractFileStorage,
    AbstractJobDispatcher,
    AbstractJobFailureSink,
    AbstractUnitOfWork,
    AbstractUVProvider,
)
from manager.application.ports.errors import EnvironmentBuildError, VenvBuildTimeoutError
from manager.application.registry import ExecutionRegistry
from manager.application.venv_builds import RunningVenvBuilds
from manager.domain.enums import (
    ExecutionStatus,
    VenvOrder,
    VenvStatus,
    WheelOffer,
    WheelStatus,
)
from manager.domain.errors import (
    BaseError,
    CustomLibraryInUseError,
    CustomLibraryNameNotFoundError,
    CustomLibraryNameTakenError,
    CustomLibraryNotFoundError,
    CustomLibraryNotPublishedError,
    CustomLibraryStillBuildingError,
    SecretNotDecryptableError,
    SystemVenvNotFoundError,
    SystemVenvProtectedError,
    UnsupportedUploadError,
    VenvNotFoundError,
    WheelFileMissingError,
    WheelInUseError,
    WheelNameMismatchError,
    WheelNotBuiltError,
    WheelNotFoundError,
    WheelSourceAlreadyUploadedError,
    WheelVersionTakenError,
)
from manager.domain.models import (
    DEFAULT_SYSTEM_KEY,
    SOURCE_ARCHIVE_SUFFIXES,
    SYSTEM_VENV_LIBS,
    WHEEL_SUFFIX,
    CustomLibrary,
    Job,
    Library,
    StorageCredentials,
    Venv,
    Wheel,
)
from manager.domain.services import offer_wheels, order_by_version

# Read in pieces so that an upload is never held in memory whole.
_UPLOAD_CHUNK_SIZE = 1024 * 1024
#: How many venvs a library refusal names before the rest become a count.
_MAX_NAMED_VENVS = 5

__all__ = [
    "CustomLibraryCRUDOrchestrator",
    "CustomLibraryReapOrchestrator",
    "JobOrchestrator",
    "VenvBuildOrchestrator",
    "VenvCRUDOrchestrator",
    "VenvUpdateCheckOrchestrator",
    "WheelBuildOrchestrator",
    "WheelCRUDOrchestrator",
]

type List[T] = list[T]


class VenvCRUDOrchestrator:
    def __init__(self, uow: AbstractUnitOfWork, running_builds: RunningVenvBuilds | None = None):
        self.uow = uow
        # Where a stop or a removal finds a build in progress to call off.
        self.running_builds = running_builds

    async def list(
        self,
        *,
        ids: List[int] | None = None,
        name_contains: str | None = None,
        order: VenvOrder = VenvOrder.DEFAULT,
        limit: int | None = None,
        offset: int | None = None,
    ) -> tuple[list[Venv], int]:
        async with self.uow:
            return await self.uow.venv_repo.list(
                ids=ids,
                name_contains=name_contains,
                order=order,
                limit=limit,
                offset=offset,
            )

    async def retrieve(self, id: int) -> Venv:
        async with self.uow:
            venv = await self.uow.venv_repo.retrieve(id=id)
        if venv is None:
            raise VenvNotFoundError(venv_id=id)
        return venv

    async def create(self, name: str, libs: List[Library], scope: str | None = None) -> Venv:
        venv = Venv(name=name, libs=libs, scope=scope)
        async with self.uow:
            venv = await self.uow.venv_repo.create(venv)
            await self.uow.commit()
        logger.info("Declared venv {} ({}) with {} libraries", venv.id, venv.name, len(venv.libs))
        return venv

    async def declare_system(self, system_key: str) -> Venv:
        """Store the system venv of this key with the libraries the sandbox pins for it.

        A stored one is declared again, to be rebuilt, when its libraries no longer
        match the pins or its last build failed; otherwise it is left as it is, so a
        restart does not rebuild a working venv.
        """
        libs = SYSTEM_VENV_LIBS[system_key]
        async with self.uow:
            venv = await self.uow.venv_repo.retrieve_by_system_key(system_key)
            if venv is None:
                venv = await self.uow.venv_repo.create(
                    Venv(name=system_key, libs=libs, system_key=system_key)
                )
            elif venv.set_libs(libs):
                venv = await self.uow.venv_repo.update(venv)
            else:
                return venv
            await self.uow.commit()
        logger.info("Declared the {} venv {}", system_key, venv.id)
        return venv

    async def update(
        self,
        id: int,
        name: str | None,
        libs: List[Library] | None,
        scope: str | None = None,
    ) -> Venv:
        """Rename the venv, replace its libraries, move it to a scope, or any of these.

        A new scope changes where its custom libraries are looked up, not what was
        built, so it alone does not send the venv back to be built. New requirements
        call off a build in progress: it builds what is no longer asked for.

        Raises:
            VenvNotFoundError: No venv with this id.
            SystemVenvProtectedError: The venv is built by the sandbox itself.
        """
        declared = False
        async with self.uow:
            # Locked: the write below carries the build state as read, and a build
            # finishing in between would otherwise be put back to how it was.
            venv = await self.uow.venv_repo.retrieve_for_update(id)
            if venv is None:
                raise VenvNotFoundError(venv_id=id)
            if venv.system_key is not None:
                raise SystemVenvProtectedError(venv_id=id)

            if name is not None and venv.name != name:
                venv.rename(name)

            if libs is not None:
                declared = venv.set_libs(libs)

            if scope is not None:
                venv.set_scope(scope)

            venv = await self.uow.venv_repo.update(venv)
            # Before the commit, while the row is locked: the build called off waits for
            # the commit and then finds the new libraries, and no build of them can have
            # started yet for this to call off instead.
            if declared and self.running_builds is not None:
                self.running_builds.cancel(id)
            await self.uow.commit()

        logger.info("Updated venv {}, status {}", venv.id, venv.status.value)
        return venv

    async def stop_build(self, id: int) -> Venv:
        """Call off the build of a venv: before it starts, or while it runs.

        A venv waiting to be built, or waiting for a custom library, is marked stopped,
        and the builder no longer picks it up. A build in progress is cancelled, uv is
        killed, and the venv is marked stopped once the build has ended. Setting its
        libraries again declares it anew. A built, failed or already stopped venv is
        left as it is.

        Raises:
            VenvNotFoundError: No venv with this id.
            SystemVenvProtectedError: The venv is built by the sandbox itself.
        """
        venv = await self._retrieve_tenant_venv(id)
        if (
            venv.status is VenvStatus.PROCESSING
            and self.running_builds is not None
            and await self.running_builds.stop(id)
        ):
            return await self._retrieve_tenant_venv(id)
        async with self.uow:
            venv = await self.uow.venv_repo.retrieve(id=id)
            if venv is None:
                raise VenvNotFoundError(venv_id=id)
            # Processing with no build running here: a restart left it so.
            if venv.status in (VenvStatus.DECLARED, VenvStatus.WAITING, VenvStatus.PROCESSING):
                venv.mark_as_stopped()
                venv = await self.uow.venv_repo.update(venv)
                await self.uow.commit()
                logger.info("Stopped the build of venv {}", id)
        return venv

    async def _retrieve_tenant_venv(self, id: int) -> Venv:
        async with self.uow:
            venv = await self.uow.venv_repo.retrieve(id=id)
        if venv is None:
            raise VenvNotFoundError(venv_id=id)
        if venv.system_key is not None:
            raise SystemVenvProtectedError(venv_id=id)
        return venv

    async def remove(self, id: int):
        """Delete the venv, calling off its build first if one is running.

        Raises:
            VenvNotFoundError: No venv with this id.
            SystemVenvProtectedError: The venv is built by the sandbox itself.
        """
        await self._retrieve_tenant_venv(id)
        if self.running_builds is not None:
            await self.running_builds.stop(id)
        async with self.uow:
            venv = await self.uow.venv_repo.retrieve(id=id)
            if venv is None:
                raise VenvNotFoundError(venv_id=id)
            if venv.system_key is not None:
                raise SystemVenvProtectedError(venv_id=id)
            await self.uow.venv_repo.remove(venv)
            await self.uow.commit()
        logger.info("Removed venv {}", id)


def _name_list(names: list[str]) -> str:
    shown = ", ".join(names[:_MAX_NAMED_VENVS])
    if len(names) > _MAX_NAMED_VENVS:
        shown = f"{shown} and {len(names) - _MAX_NAMED_VENVS} more"
    return shown


async def offered_wheels(uow: AbstractUnitOfWork, venv: Venv) -> list[Wheel]:
    """The wheels this venv's custom libraries offer, in two queries for them all.

    One query per entry would be a query per library on a tick that runs every
    five seconds, so the libraries and their wheels are read in bulk and matched
    up here.

    Raises:
        CustomLibraryNameNotFoundError: An entry names no stored library.
        CustomLibraryNotPublishedError: A library has no built version and none
            on its way.
        CustomLibraryStillBuildingError: A version the venv needs is being built.
    """
    entries = [library for library in venv.libs if library.is_custom]
    if not entries:
        return []

    async with uow:
        libraries = await uow.custom_library_repo.list_by_names(
            venv.scope, [entry.name for entry in entries]
        )
        wheels = await uow.wheel_repo.list_by_library_ids([library.id for library in libraries])

    stored = {library.name: library for library in libraries}
    by_library: dict[int, list[Wheel]] = defaultdict(list)
    for wheel in wheels:
        by_library[wheel.library_id].append(wheel)

    offered: list[Wheel] = []
    for entry in entries:
        library = stored.get(entry.name)
        if library is None:
            raise CustomLibraryNameNotFoundError(name=entry.name)

        offer = offer_wheels(by_library[library.id], specification=entry.specification)
        if offer.outcome is WheelOffer.WAIT:
            raise CustomLibraryStillBuildingError(name=entry.name)
        if offer.outcome is WheelOffer.NOTHING_BUILT:
            raise CustomLibraryNotPublishedError(name=entry.name)
        offered.extend(offer.wheels)
    return offered


async def fill_wheelhouse(
    file_storage: AbstractFileStorage, wheels: list[Wheel], directory: Path
) -> Path | None:
    """Download the offered wheels into `directory`, or answer None for none.

    None rather than an empty directory: a venv of ordinary packages should not
    have the resolver pointed at a source that holds nothing.
    """
    if not wheels:
        return None
    for wheel in wheels:
        content = await file_storage.get(wheel.wheel_key)
        (directory / wheel.wheel_filename).write_bytes(content)
    return directory


class _BuildSupersededError(Exception):
    """The venv was stopped, changed or removed while it was being built."""


def _is_current(current: Venv | None, requested: list[Library], status: VenvStatus) -> bool:
    return (
        current is not None
        and current.status is status
        and current.has_same_requirements(requested)
    )


class VenvBuildOrchestrator:
    def __init__(
        self,
        uow: AbstractUnitOfWork,
        uv_provider: AbstractUVProvider,
        file_storage: AbstractFileStorage,
        running_builds: RunningVenvBuilds | None = None,
    ):
        self.uow = uow
        self.uv_provider = uv_provider
        self.file_storage = file_storage
        # Where a stop finds this builder's build in progress; None where nothing may
        # stop it (the system venvs built at startup).
        self.running_builds = running_builds

    async def build(self, target: int | Venv):
        """Build a venv, unless it was stopped, changed or removed since it was read.

        Every write of a build goes through `_write_if_current`: a venv stopped,
        removed or given other libraries meanwhile is left alone, and nothing is
        overwritten. A build in progress can be called off through `running_builds`:
        uv is killed and the venv is marked stopped, unless it was given other
        libraries, which are then built next.
        """
        if isinstance(target, int):
            venv = await self._retrieve(id=target)
        else:
            venv = target
        if self.running_builds is None:
            await self._build_and_record(venv)
            return
        self.running_builds.begin(venv.id)
        try:
            await self._build_and_record(venv)
        finally:
            self.running_builds.end(venv.id)

    async def _build_and_record(self, venv: Venv):
        # What the build was asked for, held apart: the build stamps the installed
        # versions on its copy, and every write compares the row against this.
        requested = venv.libs
        read_status = venv.status
        # Before anything is started: a venv refused here has had nothing done to it,
        # and one that is only waiting must not look like one that is being built.
        try:
            custom_wheels = await offered_wheels(self.uow, venv)
        except CustomLibraryStillBuildingError as waiting:
            venv.mark_as_waiting()
            if await self._write_if_current(venv, requested, read_status) is not None:
                logger.info("Venv {} waits: {}", venv.id, waiting)
            return
        except BaseError as error:
            venv.mark_as_failed(error)
            if await self._write_if_current(venv, requested, read_status) is not None:
                # The row keeps only the code; the ids and names the error is about stay here.
                logger.bind(**error.fields).warning("Venv {} cannot be built: {}", venv.id, error)
            return

        venv.mark_as_processing()
        claimed = await self._write_if_current(venv, requested, read_status)
        if claimed is None:
            return
        venv = claimed
        logger.info("Building venv {} with {} libraries", venv.id, len(venv.libs))

        # A task of its own, so a stop can cancel the build without cancelling the
        # builder's tick.
        build = asyncio.create_task(self._build(venv, requested, custom_wheels))
        if self.running_builds is not None:
            self.running_builds.attach(venv.id, build)
        resolved_versions = None
        try:
            resolved_versions = await self._wait_for_build(build)
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if not build.cancelled() or (current is not None and current.cancelling()):
                # The builder itself is being cancelled (shutdown), not this build.
                raise
            await self._record_stopped(venv, requested)
            return
        except _BuildSupersededError:
            await self._drop_staging(venv)
            return
        except Exception as e:
            venv.mark_as_failed(e)
            logger.exception("Venv {} failed to build", venv.id)
        else:
            venv.mark_as_completed()
            logger.info("Venv {} built, hash {}", venv.id, venv.hash)

        await self._write_if_current(venv, requested, VenvStatus.PROCESSING, resolved_versions)

    @staticmethod
    async def _wait_for_build(build: asyncio.Task) -> dict[str, str]:
        """Await the build, killing it once it runs past `VENV_BUILD_TIMEOUT` when one is set.

        A build cut short raises `VenvBuildTimeoutError`, not `CancelledError`: the venv
        is failed, while a cancelled build reads as one a client stopped. Either way, and
        when the builder itself is cancelled, the build has ended (uv killed) on return.

        Raises:
            VenvBuildTimeoutError: The build ran past the timeout and was killed.
        """
        try:
            return await asyncio.wait_for(build, timeout=settings.VENV_BUILD_TIMEOUT)
        except TimeoutError as timeout:
            raise VenvBuildTimeoutError() from timeout

    async def _record_stopped(self, venv: Venv, requested: list[Library]):
        """Mark a venv whose build was called off as stopped, and drop its half-built copy.

        The row is read again rather than saved from the build's copy: whatever called
        the build off may have changed the venv meanwhile (moved it to another scope),
        and the build's copy would put that back. A venv given other libraries is left
        as it is: it was called off to build those, not to stop.
        """
        await self._drop_staging(venv)
        async with self.uow:
            current = await self.uow.venv_repo.retrieve_for_update(venv.id)
            if not _is_current(current, requested, VenvStatus.PROCESSING):
                logger.info(
                    "Called off the build of venv {}, changed or removed meanwhile", venv.id
                )
                return
            current.mark_as_stopped()
            await self.uow.venv_repo.update(current)
            await self.uow.commit()
        logger.info("Stopped the build of venv {}", venv.id)

    async def _drop_staging(self, venv: Venv):
        staging_path = settings.VENV_STAGING_DIR / f"venv-{venv.id}"
        if staging_path.exists():
            await self._rmtree(staging_path)

    async def prepare(self, venv: Venv) -> Venv:
        """Build the venv unless it is built, and return it as it now stands.

        A built one is not rebuilt, which would download its libraries again, but it
        gets this image's predefined packages: they may have changed with the image,
        and installing them needs no index.
        """
        venv_path = settings.VENVS_DIR / f"venv-{venv.hash}"
        if venv.status is VenvStatus.COMPLETED and venv_path.exists():
            await self._install_predefined(venv_path)
            return venv
        await self.build(venv)
        return await self._retrieve(venv.id)

    async def _install_predefined(self, venv_path: Path) -> None:
        await self.uv_provider.install_local(
            venv_path,
            *settings.PREDEFINED_VENV_PACKAGES,
            wheelhouse=settings.PREDEFINED_WHEELHOUSE_DIR,
        )

    async def _build(
        self, venv: Venv, requested: list[Library], custom_wheels: list[Wheel]
    ) -> dict[str, str]:
        """Build the venv into place and return the versions uv installed, by package."""
        staging_path = settings.VENV_STAGING_DIR / f"venv-{venv.id}"
        if staging_path.exists():
            await self._rmtree(staging_path)
        await self.uv_provider.init_venv(staging_path)

        libs = [library.requirement for library in venv.libs]
        # The wheelhouse lives only for this build, and is deliberately not cached: a
        # cache would be another place a deleted wheel could still be installed from.
        with tempfile.TemporaryDirectory() as workspace:
            if venv.system_key is not None:
                # Built at startup, which must succeed without the internet: the image
                # carries every wheel a system venv needs.
                await self.uv_provider.apply(
                    staging_path, *libs, wheelhouse=settings.SYSTEM_WHEELHOUSE_DIR, offline=True
                )
            else:
                wheelhouse = await fill_wheelhouse(
                    self.file_storage, custom_wheels, Path(workspace)
                )
                await self.uv_provider.apply(staging_path, *libs, wheelhouse=wheelhouse)
            # Returned, not applied here: stamping the libraries is what the user sees as
            # the outcome of the build, so it must not survive a step below that fails.
            resolved_versions = self.uv_provider.read_resolved_versions(staging_path)

        lock_file = self.uv_provider.get_lock_file(staging_path)
        lock_hash = hashlib.sha256(lock_file.read_bytes()).hexdigest()
        venv.hash = f"{venv.id}{lock_hash}"
        # Before the move: the orphan sweep keeps only the folders a stored hash names.
        if await self._write_if_current(venv, requested, VenvStatus.PROCESSING) is None:
            raise _BuildSupersededError

        venv_path = settings.VENVS_DIR / f"venv-{venv.hash}"
        if venv_path.exists():
            await self._rmtree(staging_path)
        else:
            os.replace(staging_path, venv_path)

        # Mandatory shared packages (dotdict, epicstaff_secrets, ...) go into every venv
        # -- freshly built or reused -- so existing venvs also pick them up on the next
        # build. They are intentionally kept out of venv.libs.
        await self._install_predefined(venv_path)
        return resolved_versions

    async def _retrieve(self, id: int) -> Venv:
        async with self.uow:
            venv = await self.uow.venv_repo.retrieve(id=id)
        if venv is None:
            raise VenvNotFoundError(venv_id=id)
        return venv

    async def _write_if_current(
        self,
        venv: Venv,
        requested: list[Library],
        expected_status: VenvStatus,
        resolved_versions: dict[str, str] | None = None,
    ) -> Venv | None:
        """Save the venv's build state if the row is still the one this build took.

        The row must still ask for `requested` and be in `expected_status`. A stop, a
        removal or other libraries saved meanwhile win over the build, which then
        writes nothing. The outcome goes onto the libraries the row holds now, with
        `resolved_versions` stamped on them when given: an edit that kept the
        requirements (a description, the order) may have been saved meanwhile, and the
        build's copy of the venv is as old as the build.

        Returns:
            The venv as saved, or None when nothing was written.
        """
        async with self.uow:
            current = await self.uow.venv_repo.retrieve_for_update(venv.id)
            if not _is_current(current, requested, expected_status):
                logger.info("Venv {} was stopped, changed or removed; the build leaves it", venv.id)
                return None
            venv.libs = current.libs
            if resolved_versions is not None:
                venv.apply_resolved_versions(resolved_versions)
            saved = await self.uow.venv_repo.update_build_state(venv)
            await self.uow.commit()
        return saved

    @staticmethod
    async def _rmtree(path: Path, /):
        return await asyncio.to_thread(shutil.rmtree, path)


class VenvUpdateCheckOrchestrator:
    """Find, for each venv the daily check covers, the version every library could be
    updated to within its specification.

    Resolves only: nothing is built or installed, and a venv keeps its status and its
    installed versions whatever the check runs into.
    """

    def __init__(
        self,
        uow: AbstractUnitOfWork,
        uv_provider: AbstractUVProvider,
        file_storage: AbstractFileStorage,
    ):
        self.uow = uow
        self.uv_provider = uv_provider
        self.file_storage = file_storage

    async def check_all(self) -> None:
        """Check every venv that is checked for updates, one at a time.

        A venv whose check fails is left as it was and the next one is checked: on an
        installation without internet every check fails, and none of that is the
        venv's fault.
        """
        async with self.uow:
            venvs = await self.uow.venv_repo.list_by_status(VenvStatus.COMPLETED)

        for venv in venvs:
            if not venv.is_checkable:
                continue
            try:
                await self.check(venv)
            except BaseError as error:
                logger.bind(**error.fields).warning(
                    "Update check of venv {} failed, left as it was: {}", venv.id, error
                )
            except Exception:
                logger.exception("Update check of venv {} failed, left as it was", venv.id)

    async def check(self, venv: Venv) -> bool:
        """Record what an update of every library of `venv` would install.

        Resolves all the libraries together, by their specifications alone, so that
        what is recorded is what updating all of them would install. The result is
        written only if the venv is still as it was read.

        Returns:
            Whether anything was recorded.
        """
        if not venv.is_checkable or all(library.is_exactly_pinned for library in venv.libs):
            return False
        venv_path = settings.VENVS_DIR / f"venv-{venv.hash}"
        if not venv_path.exists():
            logger.warning("Venv {} has no directory at {}; not checked", venv.id, venv_path)
            return False

        wheels = await offered_wheels(self.uow, venv)
        # The wheelhouse lives only for this resolution, as it does for a build.
        with tempfile.TemporaryDirectory() as workspace:
            wheelhouse = await fill_wheelhouse(self.file_storage, wheels, Path(workspace))
            versions = await self.uv_provider.resolve(
                venv_path,
                *[library.unpinned_requirement for library in venv.libs],
                wheelhouse=wheelhouse,
            )

        async with self.uow:
            current = await self.uow.venv_repo.retrieve_for_update(venv.id)
            # A save, a rebuild or a delete while the check resolved wins over the check.
            if current is None or current.libs != venv.libs or not current.is_checkable:
                logger.info("Venv {} changed during its update check; result dropped", venv.id)
                return False
            current.record_available_versions(versions)
            await self.uow.venv_repo.update(current)
            await self.uow.commit()
        logger.info("Checked venv {} for updates", venv.id)
        return True


class JobOrchestrator:
    """Accepts code-execution submissions and gets them to the worker.

    Resolves the job's venv (by id, by `system_venv`, or the default when neither is
    given), then: a COMPLETED venv dispatches now; a venv still building holds until it
    is done; a FAILED venv reports a failed result to the consumer (the job cannot run,
    but the caller still gets an outcome). Jobs are never persisted; holding is in RAM.

    The readiness gate lives only here: the dispatcher is a dumb transport adapter,
    so this is the single place that decides dispatch vs hold vs fail by venv status.

    Every submission is recorded in the execution registry, and a job that would run
    (held or queued) passes the intake gate first. A held job gets a hold deadline; it
    is failed without running if its venv is not built by then. A job handed to the
    worker queue is stamped with the moment it was queued; the worker fails it instead
    of running it once it has waited longer than the queue timeout.

    Secrets arrive sealed for transport and are opened here, before the job exists, so
    everything downstream (holding, the worker queue, the code wrapper and the output
    scrubber) only ever sees plaintext.

    Args:
        cryptographer: Opens the transport-sealed secret values.
        clock: Monotonic clock for hold deadlines, which never leave this process.
        wall_clock: Clock for `Job.queued_at`, which crosses to the worker and so must
            mean the same thing in another process.
    """

    def __init__(
        self,
        uow: AbstractUnitOfWork,
        dispatcher: AbstractJobDispatcher,
        holding: JobHoldingRegistry,
        failure_sink: AbstractJobFailureSink,
        registry: ExecutionRegistry,
        intake_gate: IntakeGate,
        *,
        cryptographer: AbstractCryptographer,
        hold_timeout: float,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
    ):
        self.uow = uow
        self.dispatcher = dispatcher
        self.holding = holding
        self.failure_sink = failure_sink
        self.registry = registry
        self.intake_gate = intake_gate
        self.cryptographer = cryptographer
        self.hold_timeout = hold_timeout
        self.clock = clock
        self.wall_clock = wall_clock

    async def submit(
        self,
        *,
        execution_id: str,
        session_id: int | None,
        code: str,
        entrypoint: str,
        global_kwargs: dict[str, Any],
        func_kwargs: dict[str, Any],
        secrets: dict[str, Any],
        venv_id: int | None,
        use_storage: bool,
        storage_allowed_paths: List[str],
        storage_org_prefix: str | None,
        storage_credentials: StorageCredentials | None,
        timeout: float | None,
        reply_to: ResultRecipient,
        scope: str | None,
        system_venv: str | None = None,
    ) -> ExecutionStatus:
        """Accept a submission, or answer for the one already accepted under its id.

        `scope` names the organization the submission belongs to. It feeds the intake
        gate's per-organization cap and the job queue's turn-taking between
        organizations: it is kept in the registry until the execution finishes or is
        forgotten, and never put on the job the worker runs.

        A re-POST of a known `execution_id` (a producer retrying after a lost 202) is
        not enqueued again: it gets the first submission's current status. While the
        first submission is still resolving its venv or being admitted, its outcome is
        not known yet -- it may still be refused -- so the re-POST is told to retry
        rather than answered QUEUED for a job that might never be queued.

        Returns:
            Where the execution is now.

        Raises:
            VenvNotFoundError: `venv_id` names no venv.
            SystemVenvNotFoundError: `system_venv`, or the default key when neither is
                given, names no venv the sandbox owns.
            SandboxOverloadedError: The sandbox cannot take the job now, or the first
                submission of this id is still being admitted.
            SecretNotDecryptableError: A secret value is not a transport ciphertext
                this sandbox can open.
        """
        self.intake_gate.check_not_in_progress(execution_id)

        known_status = self.registry.status(execution_id)
        if known_status is not None:
            logger.info("Execution {} is already known; not enqueued again", execution_id)
            return known_status

        secrets = self._open_secrets(execution_id, secrets)

        # Reserved before the first await, so a concurrent re-POST sees the id as known.
        self.registry.reserve(execution_id, scope=scope)
        try:
            venv = await self._resolve_venv(venv_id, system_venv)
            if venv.status is not VenvStatus.FAILED:
                self.intake_gate.admit(
                    execution_id,
                    scope=scope,
                    will_be_held=venv.status is not VenvStatus.COMPLETED,
                )
            job = Job(
                session_id=session_id,
                execution_id=execution_id,
                venv_id=venv.id,
                venv_hash=venv.hash,
                code=code,
                result="",
                entrypoint=entrypoint,
                secrets=secrets,
                global_kwargs=global_kwargs,
                func_kwargs=func_kwargs,
                use_storage=use_storage,
                storage_allowed_paths=storage_allowed_paths,
                storage_org_prefix=storage_org_prefix,
                storage_credentials=storage_credentials,
                timeout=timeout,
                reply_to=reply_to,
                error=None,
            )
        except BaseException:
            # Refused or interrupted before anything was enqueued: no result will ever
            # finish this id, so it must not stay reserved and count against the cap.
            self.registry.forget(execution_id)
            raise

        if venv.status is VenvStatus.FAILED:
            logger.warning("Execution {} rejected: venv {} failed to build", execution_id, venv.id)
            await self._fail(job, SandboxFailureCode.VENV_FAILED)
        elif venv.status is VenvStatus.COMPLETED:
            await self._dispatch(job)
        else:
            logger.info("Execution {} held until venv {} finishes building", execution_id, venv.id)
            self.registry.mark_held(execution_id)
            self.holding.hold(venv.id, job, deadline=self.clock() + self.hold_timeout)
            logger.log(
                BENCH_LEVEL,
                "bench {checkpoint}",
                checkpoint="exec_held",
                session_id=session_id,
                execution_id=execution_id,
                venv_id=venv.id,
            )

        return self.registry.get_status(execution_id)

    async def flush_pending(self) -> None:
        """Release held jobs: dispatch when the venv is COMPLETED, fail them if it failed.

        A job held past its hold deadline is failed first, whatever its venv's status:
        a venv stuck building (or rebuilt on purpose) must not keep jobs waiting longer
        than their producers wait for a result.

        A released job is dispatched even when the in-flight cap is full: it was
        admitted already and has waited for its venv, and the worker's run gate still
        bounds what runs at once. The cap is thus exceeded by at most the held cap.
        An organization's share is not: its held jobs already count toward it.
        """
        for job in self.holding.release_overdue(self.clock()):
            logger.warning("Execution {} held past its hold deadline; not run", job.execution_id)
            await self._fail(job, SandboxFailureCode.HOLD_TIMEOUT)

        for venv_id in self.holding.pending_venv_ids():
            async with self.uow:
                venv = await self.uow.venv_repo.retrieve(venv_id)

            if venv is None or venv.status is VenvStatus.FAILED:
                for job in self.holding.release(venv_id):
                    await self._fail(job, SandboxFailureCode.VENV_FAILED)
                continue

            if venv.status is VenvStatus.COMPLETED:
                for job in self.holding.release(venv_id):
                    # The venv had no hash when the job was held; stamp the built one.
                    job.venv_hash = venv.hash
                    await self._dispatch(job)

    async def _dispatch(self, job: Job) -> None:
        """Hand a job to the worker, reporting a failed dispatch as a failed run.

        Queue time starts here, not at submission: time spent held while the venv
        builds is not queue time.

        The caller was already answered 202, so the only way it learns about a job
        that never reached the worker is a result. Staying silent would leave it
        waiting for one for good, and the credentials it issued unrevoked.
        """
        job.queued_at = self.wall_clock()
        self.registry.mark_queued(job.execution_id, venv_hash=job.venv_hash)
        try:
            await self.dispatcher.dispatch(job)
        except Exception as error:
            # Type only: a validation error's text would quote the job's secrets.
            logger.error("Failed to dispatch job {}: {}", job.execution_id, type(error).__name__)
            await self._fail(job, SandboxFailureCode.DISPATCH_FAILED)

    def _open_secrets(self, execution_id: str, secrets: dict[str, Any]) -> dict[str, str]:
        opened: dict[str, str] = {}
        for name, sealed in secrets.items():
            try:
                # The wire contract allows any JSON value; only a string can be a ciphertext.
                if not isinstance(sealed, str):
                    raise CryptographerError
                opened[name] = self.cryptographer.decrypt(sealed)
            except CryptographerError:
                # The name only: the value, sealed or not, stays out of logs and answers.
                logger.warning(
                    "Execution {} rejected: secret {} could not be decrypted", execution_id, name
                )
                raise SecretNotDecryptableError(name=name) from None
        return opened

    async def _fail(self, job: Job, failure: SandboxFailureCode) -> None:
        await self.failure_sink.fail(
            job.execution_id,
            failure,
            session_id=job.session_id,
            reply_to=job.reply_to,
        )

    async def _resolve_venv(self, venv_id: int | None, system_venv: str | None) -> Venv:
        if venv_id is not None:
            async with self.uow:
                venv = await self.uow.venv_repo.retrieve(venv_id)
            if venv is None:
                raise VenvNotFoundError(venv_id=venv_id)
            return venv

        system_key = system_venv or DEFAULT_SYSTEM_KEY
        async with self.uow:
            venv = await self.uow.venv_repo.retrieve_by_system_key(system_key)
        if venv is None:
            raise SystemVenvNotFoundError(system_key=system_key)
        return venv


class CustomLibraryCRUDOrchestrator:
    # No file storage: a library holds no files of its own, and deleting the files its
    # wheels hold is the reaper's job, not this one's.
    def __init__(self, uow: AbstractUnitOfWork):
        self.uow = uow

    async def list(
        self,
        ids: list[int] | None,
        limit: int | None,
        offset: int | None,
    ) -> tuple[list[tuple[CustomLibrary, list[Wheel]]], int]:
        """One page of libraries, each with its versions, and the total before paging.

        The versions of the whole page are read in one query rather than one per
        library: a reader is shown what state a library's builds are in, and that
        must not cost a round trip per row.
        """
        async with self.uow:
            objs, total = await self.uow.custom_library_repo.list(
                ids=ids, limit=limit, offset=offset
            )
            wheels = await self.uow.wheel_repo.list_by_library_ids([obj.id for obj in objs])

        by_library: dict[int, list[Wheel]] = defaultdict(list)
        for wheel in wheels:
            by_library[wheel.library_id].append(wheel)
        return [(obj, by_library[obj.id]) for obj in objs], total

    # `builtins.list`: the method named `list` above shadows the builtin for every
    # annotation in this class body from here on.
    async def retrieve(self, id: int) -> tuple[CustomLibrary, builtins.list[Wheel]]:
        """One library and its versions.

        Raises:
            CustomLibraryNotFoundError: No library with this id.
        """
        async with self.uow:
            obj = await self._retrieve(id)
            return obj, await self.uow.wheel_repo.list(id)

    async def create(self, name: str | None, scope: str | None = None) -> CustomLibrary:
        """Create a library, named or not.

        Raises:
            CustomLibraryNameTakenError: Some library of this scope already has this name.
        """
        obj = CustomLibrary(name=name, scope=scope)
        async with self.uow:
            # Against `obj.name`, not `name`: the domain canonicalizes on construction,
            # and it is the canonical spelling that has to be unique. An unnamed library
            # never clashes with anything -- the partial unique index does not even
            # look at a null name -- so there is nothing to check for one.
            if obj.name is not None:
                await self._reject_taken_name(obj.scope, obj.name)
            obj = await self.uow.custom_library_repo.create(obj)
            await self.uow.commit()
        logger.info("Created custom library {} ({})", obj.id, obj.name or "unnamed")
        return obj

    async def create_for(self, filename: str, scope: str | None = None) -> CustomLibrary:
        """Create a library for an upload: a wheel names it at once, no name ever
        typed; a source archive's distribution is not known until it builds, so it
        starts unnamed and a later build names it.

        Raises:
            UnsupportedUploadError: The filename ends in a wheel's suffix but does not
                parse as one.
            CustomLibraryNameTakenError: A wheel's name is already another library's.
        """
        if not filename.lower().endswith(WHEEL_SUFFIX):
            return await self.create(None, scope)
        try:
            name, _, _, _ = parse_wheel_filename(filename)
        except InvalidWheelFilename as error:
            raise UnsupportedUploadError(str(error), filename=filename) from error
        return await self.create(str(name), scope)

    async def update(self, id: int, scope: str) -> CustomLibrary:
        """Move the library to a scope.

        Raises:
            CustomLibraryNotFoundError: No library with this id.
            CustomLibraryNameTakenError: Another library of that scope has this name.
        """
        async with self.uow:
            obj = await self._retrieve(id)
            if obj.scope != scope:
                if obj.name is not None:
                    await self._reject_taken_name(scope, obj.name)
                obj.set_scope(scope)
                obj = await self.uow.custom_library_repo.update(obj)
                await self.uow.commit()
                logger.info("Moved custom library {} to scope {}", id, scope)
        return obj

    async def remove(self, id: int):
        """Mark the library and every wheel of it deleted.

        Nothing is removed here: the artifacts are in the object store, which this
        transaction cannot roll back, so a background task deletes them and the rows
        afterwards. Until it does, the library answers no read.
        """
        async with self.uow:
            obj = await self._retrieve(id)

            # Refused rather than cascaded: a venv naming a library that is gone would
            # fail on its next build, and its author never asked for that.
            users = await self.uow.venv_repo.list_using_custom_library(obj.scope, obj.name)
            if users:
                raise CustomLibraryInUseError(
                    custom_library_id=id,
                    library_name=obj.name,
                    venv_names=_name_list(sorted(venv.name for venv in users)),
                )

            obj.mark_as_deleted()
            await self.uow.custom_library_repo.update(obj)

            # Marked now rather than left to the reaper to work out: reads are scoped
            # to live rows, so the wheels have to stop answering the moment the library
            # does, and the reaper deletes what is marked, nothing else.
            wheels = await self.uow.wheel_repo.list(id)
            for wheel in wheels:
                wheel.mark_as_deleted()
                await self.uow.wheel_repo.update(wheel)

            await self.uow.commit()
        logger.info("Marked custom library {} and its {} wheels as deleted", id, len(wheels))

    async def _retrieve(self, id: int) -> CustomLibrary:
        obj = await self.uow.custom_library_repo.retrieve(id)
        if obj is None:
            raise CustomLibraryNotFoundError(custom_library_id=id)
        return obj

    async def _reject_taken_name(self, scope: str | None, name: str):
        """Refuse a canonical name another library of this scope already answers to.

        The partial unique index is what actually enforces this; the lookup is here so
        that the ordinary case is a 409 naming the library rather than a failed write.

        Raises:
            CustomLibraryNameTakenError: Some other library of this scope already has
                this name.
        """
        if await self.uow.custom_library_repo.retrieve_by_name(scope, name) is not None:
            raise CustomLibraryNameTakenError(name=name)


class WheelCRUDOrchestrator:
    def __init__(self, uow: AbstractUnitOfWork, file_storage: AbstractFileStorage):
        self.uow = uow
        self.file_storage = file_storage

    async def list(self, library_id: int) -> list[Wheel]:
        """This library's versions, newest first."""
        async with self.uow:
            return order_by_version(await self.uow.wheel_repo.list(library_id))

    async def retrieve(self, library_id: int, id: int) -> Wheel:
        async with self.uow:
            return await self._retrieve(library_id, id)

    async def download_wheel(self, library_id: int, id: int) -> tuple[bytes, str]:
        """Return the wheel's bytes and the name it was stored under.

        Only a `completed` wheel has a file to hand out. Every other status either has
        no wheel yet or never will, and an upload still in flight has a name on the row
        before it has bytes in the object store, so the status is what is checked here.

        Note:
            Reads the whole wheel into memory. An upload cannot exceed the request body
            limit, so neither can what comes back.

        Raises:
            WheelNotFoundError: No wheel with this id in this library. Rendered as 404.
            WheelNotBuiltError: There is no wheel file to return. Rendered as 409.
            WheelFileMissingError: The wheel is built, but the object store no longer
                holds its file. Rendered as 409.
        """
        async with self.uow:
            obj = await self._retrieve(library_id, id)

        if obj.status is not WheelStatus.COMPLETED or obj.wheel_key is None:
            raise WheelNotBuiltError(wheel_id=id, status=obj.status.value)
        try:
            content = await self.file_storage.get(obj.wheel_key)
        except FileNotFoundError as error:
            raise WheelFileMissingError(wheel_id=id, key=obj.wheel_key) from error
        return content, obj.wheel_filename

    async def upload(self, library_id: int, file: UploadFile) -> Wheel:
        """Store an uploaded wheel or source archive as a new version of this library.

        A wheel is complete on arrival and ends up `completed`; a source archive ends up
        `declared`, which is what has the background builder pick it up.

        The row is written before the file, in `processing`, because the key it is stored
        under is derived from its id. Only once the file is in the object store does the
        row take its real status, so nothing ever claims to be usable before its bytes
        are there.

        Raises:
            CustomLibraryNotFoundError: No library with this id. Rendered as 404.
            UnsupportedUploadError: Not a wheel or a source archive, or a wheel whose
                name does not parse. Rendered as 400.
            WheelNameMismatchError: An uploaded wheel built for another distribution
                than the library's name, or than an earlier wheel's. Rendered as 400.
            CustomLibraryNameTakenError: This is the library's first wheel, and its
                name is already another library's. Rendered as 409.
            WheelSourceAlreadyUploadedError: This library already holds this exact file.
                Rendered as 409.
            WheelVersionTakenError: This library already holds that version.
                Rendered as 409.
        """
        filename = PurePosixPath(file.filename or "").name
        checksum = await self._checksum(file)

        async with self.uow:
            library = await self._retrieve_library(library_id)
            duplicate = await self.uow.wheel_repo.retrieve_by_sha256(library_id, checksum)
            if duplicate is not None:
                raise WheelSourceAlreadyUploadedError(
                    custom_library_id=library_id, wheel_id=duplicate.id
                )

            obj, version, name = self._declare(library, filename, checksum)
            if name is not None:
                await self._name_or_match(library, name)
            if version is not None:
                await self._reject_taken_version(library_id, version)
            obj = await self.uow.wheel_repo.create(obj)
            await self.uow.commit()

        # shortcut: a crash between the commit above and the status below strands the row
        # in `processing`, where nothing picks it up again. Upgrade when the build moves
        # to its own worker, which needs a sweep for stale `processing` rows anyway.
        key = obj.wheel_key if version is not None else obj.source_key
        try:
            await self.file_storage.put(key, file.file)
        except Exception as error:
            logger.exception("Failed to store the upload for wheel {}", obj.id)
            obj.mark_as_failed(error)
            await self._update(obj)
            raise

        if version is not None:
            obj.mark_as_completed(version, obj.wheel_filename)
        else:
            obj.mark_as_declared()
        obj = await self._update(obj)
        logger.info(
            "Stored {} as wheel {} of custom library {}, status {}",
            filename,
            obj.id,
            library_id,
            obj.status.value,
        )
        return obj

    def _declare(
        self, library: CustomLibrary, filename: str, checksum: str
    ) -> tuple[Wheel, str | None, str | None]:
        """Build the row for an upload, and what it tells about the distribution.

        The version and the name are handed back rather than checked here: a wheel
        carries both in its own filename, while the source archive below has neither
        until it is built, and whether either agrees with the library is the caller's
        question to put to both kinds the same way.

        Raises:
            UnsupportedUploadError: The name is neither a wheel nor a source archive, or
                is a wheel the packaging rules cannot read.
        """
        lowered = filename.lower()
        if lowered.endswith(WHEEL_SUFFIX):
            try:
                name, version, _, _ = parse_wheel_filename(filename)
            except InvalidWheelFilename as error:
                raise UnsupportedUploadError(str(error), filename=filename) from error
            obj = Wheel(
                library_id=library.id,
                wheel_filename=filename,
                upload_sha256=checksum,
                status=WheelStatus.PROCESSING,
            )
            return obj, str(version), str(name)

        if lowered.endswith(SOURCE_ARCHIVE_SUFFIXES):
            obj = Wheel(
                library_id=library.id,
                source_filename=filename,
                upload_sha256=checksum,
                status=WheelStatus.PROCESSING,
            )
            return obj, None, None

        raise UnsupportedUploadError(filename=filename)

    async def _name_or_match(self, library: CustomLibrary, name: str):
        """Name the library the first time a wheel reveals its distribution, or check
        that a later one agrees with the name an earlier wheel or build already gave it.

        Both sides are canonical: `parse_wheel_filename` normalizes, and so does the
        library on construction.

        Raises:
            CustomLibraryNameTakenError: Some other library already has this name.
            WheelNameMismatchError: The wheel was built for another distribution.
        """
        if library.name is None:
            library.assign_name(name)
            if (
                await self.uow.custom_library_repo.retrieve_by_name(library.scope, library.name)
                is not None
            ):
                raise CustomLibraryNameTakenError(name=library.name)
            await self.uow.custom_library_repo.update(library)
            return
        if name != library.name:
            raise WheelNameMismatchError(
                wheel_name=name,
                custom_library_id=library.id,
                library_name=library.name,
            )

    @staticmethod
    async def _checksum(file: UploadFile) -> str:
        """Return the hex sha256 of the upload, leaving it rewound for the caller."""
        digest = hashlib.sha256()
        await file.seek(0)
        while chunk := await file.read(_UPLOAD_CHUNK_SIZE):
            digest.update(chunk)
        await file.seek(0)
        return digest.hexdigest()

    async def _retrieve_library(self, library_id: int) -> CustomLibrary:
        library = await self.uow.custom_library_repo.retrieve(library_id)
        if library is None:
            raise CustomLibraryNotFoundError(custom_library_id=library_id)
        return library

    async def _reject_taken_version(self, library_id: int, version: str):
        """Refuse a version this library already published.

        Raises:
            WheelVersionTakenError: Some wheel of this library already has it.
        """
        if await self.uow.wheel_repo.retrieve_by_version(library_id, version) is not None:
            raise WheelVersionTakenError(custom_library_id=library_id, version=version)

    async def _update(self, obj: Wheel) -> Wheel:
        async with self.uow:
            obj = await self.uow.wheel_repo.update(obj)
            await self.uow.commit()
        return obj

    async def remove(self, library_id: int, id: int):
        """Mark the wheel deleted.

        Nothing is removed here: the files are in the object store, which this
        transaction cannot roll back, so a background task deletes them and the row
        afterwards. The version and the upload it occupied are free again at once,
        which is what makes replacing a published version a delete and a re-upload.
        """
        async with self.uow:
            obj = await self._retrieve(library_id, id)
            await self._reject_installed_version(library_id, obj)
            obj.mark_as_deleted()
            await self.uow.wheel_repo.update(obj)
            await self.uow.commit()
        logger.info("Marked wheel {} of custom library {} as deleted", id, library_id)

    async def _reject_installed_version(self, library_id: int, obj: Wheel):
        """Refuse a version some venv already has installed.

        An unbuilt version carries no number, so nothing can be holding it. A venv
        that names the library with only a specification is not holding it either: a
        specification is a range the build has not chosen from.

        Raises:
            WheelInUseError: Some venv has resolved to exactly this version.
        """
        if obj.version is None:
            return

        library = await self._retrieve_library(library_id)
        users = [
            venv
            for venv in await self.uow.venv_repo.list_using_custom_library(
                library.scope, library.name
            )
            if venv.pins_custom_library(library.name, obj.version)
        ]
        if users:
            raise WheelInUseError(
                custom_library_id=library_id, version=obj.version, venv_count=len(users)
            )

    async def _retrieve(self, library_id: int, id: int) -> Wheel:
        obj = await self.uow.wheel_repo.retrieve(library_id, id)
        if obj is None:
            raise WheelNotFoundError(wheel_id=id)
        return obj


class WheelBuildOrchestrator:
    """Turns a declared wheel's source archive into a wheel in the object store.

    The build runs `uv` on a client's source, which executes that source's build
    backend. It is not isolated yet; see `UVProvider._build_env` for what it is kept
    away from in the meantime.
    """

    def __init__(
        self,
        uow: AbstractUnitOfWork,
        file_storage: AbstractFileStorage,
        uv_provider: AbstractUVProvider,
    ):
        self.uow = uow
        self.file_storage = file_storage
        self.uv_provider = uv_provider

    async def build(self, wheel: Wheel):
        """Build `wheel` and record the outcome on its row.

        Never raises: a build fails for reasons that belong to the uploaded source, so
        the failure is the result, reported through the row's status and `error`.
        """
        wheel.mark_as_processing()
        wheel = await self._update(wheel)
        logger.info("Building wheel {} of custom library {}", wheel.id, wheel.library_id)

        try:
            version = await self._build(wheel)
        except Exception as error:
            wheel.mark_as_failed(error)
            logger.exception("Wheel {} failed to build", wheel.id)
        else:
            wheel.mark_as_completed(version, wheel.wheel_filename)
            logger.info("Wheel {} built as {} {}", wheel.id, wheel.wheel_filename, version)

        await self._update(wheel)

    async def _build(self, wheel: Wheel) -> str:
        """Build the source archive and store the wheel it produces.

        Sets `wheel_filename` before the upload, because the key the wheel is stored
        under is derived from it. The version is returned rather than recorded, so that
        a build which fails after this point leaves it unclaimed and the next attempt
        can still take it.

        Raises:
            EnvironmentBuildError: There is no source archive, or the build produced nothing.
            WheelNameMismatchError: The source builds a different distribution.
            WheelVersionTakenError: This library already holds that version.
        """
        if wheel.source_key is None or wheel.source_filename is None:
            raise EnvironmentBuildError("This wheel has no source archive to build.")

        archive = await self.file_storage.get(wheel.source_key)
        with tempfile.TemporaryDirectory() as workspace:
            root = Path(workspace)
            source_dir = root / "source"
            output_dir = root / "wheel"
            await asyncio.to_thread(self._unpack, archive, wheel.source_filename, source_dir)

            built = await self.uv_provider.build_wheel(self._project_root(source_dir), output_dir)
            name, version, _, _ = parse_wheel_filename(built.name)
            await self._check(wheel, name, str(version))

            wheel.wheel_filename = built.name
            with built.open("rb") as handle:
                await self.file_storage.put(wheel.wheel_key, handle)

        return str(version)

    async def _check(self, wheel: Wheel, name: str, version: str):
        """Hold what the build produced to what the upload promised.

        The archive's own metadata decides the name and the version, and nothing checked
        either before the build: a source may declare any distribution, and the version
        it carries only becomes known here. The first build a library sees names it, the
        same as a wheel uploaded directly; a later one must agree with the name a build
        or a wheel already gave it.

        Raises:
            CustomLibraryNameTakenError: This is the library's first build, and the
                distribution it builds is already another library's.
            WheelNameMismatchError: The source builds a different distribution than the
                one a wheel or an earlier build already named the library.
            WheelVersionTakenError: This library already holds that version.
        """
        async with self.uow:
            library = await self.uow.custom_library_repo.retrieve(wheel.library_id)
            if library is not None:
                if library.name is None:
                    library.assign_name(name)
                    if (
                        await self.uow.custom_library_repo.retrieve_by_name(
                            library.scope, library.name
                        )
                        is not None
                    ):
                        raise CustomLibraryNameTakenError(name=library.name)
                    await self.uow.custom_library_repo.update(library)
                elif name != library.name:
                    raise WheelNameMismatchError(
                        wheel_name=name,
                        custom_library_id=wheel.library_id,
                        library_name=library.name,
                    )
            taken = await self.uow.wheel_repo.retrieve_by_version(wheel.library_id, version)
            if taken is not None and taken.id != wheel.id:
                raise WheelVersionTakenError(custom_library_id=wheel.library_id, version=version)
            await self.uow.commit()

    @staticmethod
    def _unpack(archive: bytes, filename: str, destination: Path):
        """Extract the uploaded archive into `destination`.

        Members that would land outside it are refused: the archive is a client's file,
        and both formats can name paths that escape the directory they unpack into.

        shortcut: the extracted size is not bounded, so a crafted archive can still fill
        the disk. Upgrade when the build moves into its own isolated worker.
        """
        destination.mkdir(parents=True, exist_ok=True)
        buffer = io.BytesIO(archive)
        if filename.lower().endswith(".zip"):
            with zipfile.ZipFile(buffer) as bundle:
                bundle.extractall(destination)
            return
        with tarfile.open(fileobj=buffer, mode="r:*") as bundle:
            bundle.extractall(destination, filter="data")

    @staticmethod
    def _project_root(path: Path) -> Path:
        """Return the directory the build should run in.

        A source distribution unpacks into one directory named after itself, so the
        project is a level down unless the archive was packed without that wrapper.
        """
        if (path / "pyproject.toml").exists() or (path / "setup.py").exists():
            return path
        entries = [entry for entry in path.iterdir() if entry.is_dir()]
        return entries[0] if len(entries) == 1 else path

    async def _update(self, wheel: Wheel) -> Wheel:
        async with self.uow:
            wheel = await self.uow.wheel_repo.update(wheel)
            await self.uow.commit()
        return wheel


class CustomLibraryReapOrchestrator:
    """Removes what a delete only marked: the artifacts first, then the rows.

    The object store and the database cannot be committed together, so a delete marks
    and this takes the two steps apart. Both are idempotent, which is what makes a run
    that stopped halfway harmless: deleting an object that is not there is not an
    error, and a row that outlived its files is simply dropped on the next pass.
    """

    def __init__(self, uow: AbstractUnitOfWork, file_storage: AbstractFileStorage):
        self.uow = uow
        self.file_storage = file_storage

    async def reap(self):
        """Delete the files and rows of everything currently marked deleted.

        Wheels go first and libraries second: the foreign key cascades, so dropping a
        library while a wheel it could not reap is still stored would take that row
        with it and strand the wheel's files for good.

        One failure does not stop the pass. What could not be reaped stays marked, so
        the next run picks it up again.
        """
        async with self.uow:
            wheels = await self.uow.wheel_repo.list_deleted()
            libraries = await self.uow.custom_library_repo.list_deleted()

        reaped_wheels = sum([await self._reap_wheel(wheel) for wheel in wheels])
        reaped_libraries = sum([await self._reap_library(library) for library in libraries])

        if reaped_wheels or reaped_libraries:
            logger.info(
                "Reaped {} of {} marked wheels and {} of {} marked custom libraries",
                reaped_wheels,
                len(wheels),
                reaped_libraries,
                len(libraries),
            )

    async def _reap_wheel(self, wheel: Wheel) -> bool:
        """Delete this wheel's files and then its row. Returns whether it is gone.

        The files go first: a row deleted before them is the one order that loses
        track of what is left in the object store.
        """
        try:
            for key in (wheel.source_key, wheel.wheel_key):
                if key is not None:
                    await self.file_storage.delete(key)
            async with self.uow:
                await self.uow.wheel_repo.remove(wheel)
                await self.uow.commit()
        except Exception:
            logger.exception("Could not reap wheel {}; it stays marked for the next pass", wheel.id)
            return False
        return True

    async def _reap_library(self, library: CustomLibrary) -> bool:
        """Delete this library's row once no wheel of it is left. Returns whether it is gone."""
        try:
            async with self.uow:
                remaining = await self.uow.wheel_repo.count_by_library(library.id)
                if remaining:
                    logger.debug(
                        "Custom library {} still has {} wheels to reap first",
                        library.id,
                        remaining,
                    )
                    return False
                await self.uow.custom_library_repo.remove(library)
                await self.uow.commit()
        except Exception:
            logger.exception(
                "Could not reap custom library {}; it stays marked for the next pass", library.id
            )
            return False
        return True
