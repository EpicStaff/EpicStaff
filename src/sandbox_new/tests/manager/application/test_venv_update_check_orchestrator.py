"""Behavior of the daily check for library updates.

The check resolves every library of a built venv by its specification alone and
records, per library, what an update would install. It never builds or installs, and
nothing it runs into changes the venv's own state.
"""

from manager.application.orchestrators import VenvUpdateCheckOrchestrator
from manager.application.ports.errors import EnvironmentBuildError
from manager.domain.enums import VenvStatus, WheelStatus
from manager.domain.models import CustomLibrary, Wheel
from tests.builders import make_library, make_venv


def built_venv(venvs_dir, uow, *, hash="1abc", **overrides):
    """A completed venv with its directory on disk, as a successful build leaves it."""
    fields = {
        "name": "data",
        "status": VenvStatus.COMPLETED,
        "hash": hash,
        "libs": [make_library(name="pandas", specification=">=2.0", version="2.1.0")],
        **overrides,
    }
    (venvs_dir / f"venv-{hash}").mkdir()
    return uow.venv_repo.seed(make_venv(**fields))[0]


def check_orchestrator(uow, uv_provider, file_storage):
    return VenvUpdateCheckOrchestrator(uow, uv_provider, file_storage)


async def test_records_the_version_an_update_would_install(
    uow, uv_provider, venvs_dir, file_storage
):
    venv = built_venv(venvs_dir, uow)
    uv_provider.resolve_result = {"pandas": "2.2.0", "numpy": "2.1.0"}

    await check_orchestrator(uow, uv_provider, file_storage).check_all()

    stored = uow.venv_repo.rows[venv.id]
    assert stored.libs[0].available_version == "2.2.0"
    assert stored.libs[0].version == "2.1.0"
    assert stored.status is VenvStatus.COMPLETED


async def test_resolves_by_specification_not_by_the_installed_version(
    uow, uv_provider, venvs_dir, file_storage
):
    venv = built_venv(
        venvs_dir,
        uow,
        libs=[
            make_library(name="pandas", specification=">=2.0", version="2.1.0"),
            make_library(name="requests[socks]", specification=">=2.0", version="2.31.0"),
            make_library(name="numpy", specification="==2.0.0", version="2.0.0"),
        ],
    )

    await check_orchestrator(uow, uv_provider, file_storage).check_all()

    [(venv_path, libs)] = uv_provider.resolve_calls
    assert venv_path == venvs_dir / f"venv-{venv.hash}"
    assert libs == ("pandas>=2.0", "requests[socks]>=2.0", "numpy==2.0.0")


async def test_check_all_skips_venvs_that_are_not_checked(
    uow, uv_provider, venvs_dir, file_storage
):
    built_venv(venvs_dir, uow, hash="1system", system_key="file_extractor")
    built_venv(venvs_dir, uow, hash="3failed", status=VenvStatus.FAILED)
    built_venv(venvs_dir, uow, hash="4building", status=VenvStatus.PROCESSING)

    await check_orchestrator(uow, uv_provider, file_storage).check_all()

    assert uv_provider.resolve_calls == []


async def test_skips_a_venv_whose_libraries_are_all_exactly_pinned(
    uow, uv_provider, venvs_dir, file_storage
):
    built_venv(
        venvs_dir,
        uow,
        libs=[make_library(name="numpy", specification="==2.0.0", version="2.0.0")],
    )

    await check_orchestrator(uow, uv_provider, file_storage).check_all()

    assert uv_provider.resolve_calls == []


async def test_skips_a_venv_whose_directory_is_gone(uow, uv_provider, venvs_dir, file_storage):
    venv = built_venv(venvs_dir, uow)
    (venvs_dir / f"venv-{venv.hash}").rmdir()

    await check_orchestrator(uow, uv_provider, file_storage).check_all()

    assert uv_provider.resolve_calls == []
    assert uow.venv_repo.rows[venv.id].status is VenvStatus.COMPLETED


async def test_a_failed_check_leaves_the_venv_as_it_was_and_checks_the_next(
    uow, uv_provider, venvs_dir, file_storage
):
    """No internet, a conflict: either way the venv still works as built."""
    first = built_venv(venvs_dir, uow, hash="1first")
    second = built_venv(venvs_dir, uow, hash="2second")
    calls = 0
    original_resolve = uv_provider.resolve

    async def fail_first(venv_path, *libs, wheelhouse=None):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise EnvironmentBuildError()
        return await original_resolve(venv_path, *libs, wheelhouse=wheelhouse)

    uv_provider.resolve = fail_first
    uv_provider.resolve_result = {"pandas": "2.2.0"}

    await check_orchestrator(uow, uv_provider, file_storage).check_all()

    failed = uow.venv_repo.rows[first.id]
    assert failed.status is VenvStatus.COMPLETED
    assert (failed.error_code, failed.error) == (None, None)
    assert failed.libs[0].available_version is None
    assert uow.venv_repo.rows[second.id].libs[0].available_version == "2.2.0"


async def test_an_unexpected_failure_does_not_stop_the_round(
    uow, uv_provider, venvs_dir, file_storage
):
    venv = built_venv(venvs_dir, uow)
    uv_provider.fail_resolve = RuntimeError("uv vanished")

    await check_orchestrator(uow, uv_provider, file_storage).check_all()

    assert uow.venv_repo.rows[venv.id].status is VenvStatus.COMPLETED


async def test_discards_the_result_when_the_libraries_changed_during_the_check(
    uow, uv_provider, venvs_dir, file_storage
):
    venv = built_venv(venvs_dir, uow)
    saved = [make_library(name="pandas", specification=">=2.0,<2.2", version="2.1.0")]
    original_resolve = uv_provider.resolve

    async def user_saves_meanwhile(venv_path, *libs, wheelhouse=None):
        stored = uow.venv_repo.rows[venv.id]
        uow.venv_repo.rows[venv.id] = stored.model_copy(update={"libs": saved})
        return await original_resolve(venv_path, *libs, wheelhouse=wheelhouse)

    uv_provider.resolve = user_saves_meanwhile
    uv_provider.resolve_result = {"pandas": "2.2.0"}

    recorded = await check_orchestrator(uow, uv_provider, file_storage).check(venv)

    assert recorded is False
    assert uow.venv_repo.rows[venv.id].libs == saved


async def test_discards_the_result_when_the_venv_was_rebuilt_during_the_check(
    uow, uv_provider, venvs_dir, file_storage
):
    venv = built_venv(venvs_dir, uow)
    original_resolve = uv_provider.resolve

    async def rebuild_meanwhile(venv_path, *libs, wheelhouse=None):
        stored = uow.venv_repo.rows[venv.id]
        uow.venv_repo.rows[venv.id] = stored.model_copy(update={"status": VenvStatus.DECLARED})
        return await original_resolve(venv_path, *libs, wheelhouse=wheelhouse)

    uv_provider.resolve = rebuild_meanwhile
    uv_provider.resolve_result = {"pandas": "2.2.0"}

    assert await check_orchestrator(uow, uv_provider, file_storage).check(venv) is False
    stored = uow.venv_repo.rows[venv.id]
    assert stored.status is VenvStatus.DECLARED
    assert stored.libs[0].available_version is None


async def test_discards_the_result_when_the_venv_was_deleted_during_the_check(
    uow, uv_provider, venvs_dir, file_storage
):
    venv = built_venv(venvs_dir, uow)
    original_resolve = uv_provider.resolve

    async def delete_meanwhile(venv_path, *libs, wheelhouse=None):
        del uow.venv_repo.rows[venv.id]
        return await original_resolve(venv_path, *libs, wheelhouse=wheelhouse)

    uv_provider.resolve = delete_meanwhile
    uv_provider.resolve_result = {"pandas": "2.2.0"}

    assert await check_orchestrator(uow, uv_provider, file_storage).check(venv) is False
    assert venv.id not in uow.venv_repo.rows


async def test_saves_only_what_it_found_on_the_venv_as_stored(
    uow, uv_provider, venvs_dir, file_storage
):
    """The write goes through the venv read under the lock, so its other fields stay as stored."""
    venv = built_venv(venvs_dir, uow, error_code=None)
    uv_provider.resolve_result = {"pandas": "2.2.0"}

    assert await check_orchestrator(uow, uv_provider, file_storage).check(venv) is True
    stored = uow.venv_repo.rows[venv.id]
    assert (stored.name, stored.status, stored.hash) == (venv.name, venv.status, venv.hash)
    assert stored.libs[0].available_version == "2.2.0"
    assert uow.commits == 1


async def test_offers_the_stored_wheels_to_the_resolution(
    uow, uv_provider, venvs_dir, file_storage
):
    library = uow.custom_library_repo.seed(CustomLibrary(name="acme-core"))[0]
    wheel = uow.wheel_repo.seed(
        Wheel(
            library_id=library.id,
            wheel_filename="acme_core-1.5.0-py3-none-any.whl",
            upload_sha256="1".ljust(64, "0"),
            version="1.5.0",
            status=WheelStatus.COMPLETED,
        )
    )[0]
    file_storage.objects[wheel.wheel_key] = b"the acme-core 1.5.0 wheel"
    built_venv(
        venvs_dir,
        uow,
        libs=[
            make_library(name="acme-core", specification=">=1", version="1.4.2", is_custom=True)
        ],
    )

    await check_orchestrator(uow, uv_provider, file_storage).check_all()

    assert uv_provider.resolve_wheelhouse_contents == [["acme_core-1.5.0-py3-none-any.whl"]]
