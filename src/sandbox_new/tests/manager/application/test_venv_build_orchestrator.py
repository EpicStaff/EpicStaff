"""Behavior of the venv build orchestrator.

The hash is a sha256 of the lock file the provider writes, so ``FakeUVProvider`` writes
a real one -- a canned hash would leave that derivation untested.
"""

import asyncio
import hashlib

import pytest

from manager.application.orchestrators import VenvBuildOrchestrator, VenvCRUDOrchestrator
from manager.application.venv_builds import RunningVenvBuilds
from manager.domain.enums import VenvStatus, WheelStatus
from manager.application.ports.errors import PackageNotFoundError
from manager.domain.errors import VenvNotFoundError
from manager.domain.models import CustomLibrary, Wheel
from tests.builders import make_library, make_venv
from tests.fakes import FakeUnitOfWork
from tests.fakes.repositories import FakeCustomLibraryRepository, FakeWheelRepository
from manager import settings as _manager_settings

# Read at import, before the `venvs_dir` fixture narrows it for a test.
_SERVICE_PREDEFINED_VENV_PACKAGES = _manager_settings.PREDEFINED_VENV_PACKAGES


def expected_hash(venv_id: int, libs: list[str]) -> str:
    return f"{venv_id}{hashlib.sha256('\n'.join(libs).encode('utf-8')).hexdigest()}"


async def test_build_completes_the_venv_and_moves_it_into_place(uow, uv_provider, venvs_dir, file_storage):
    stored = uow.venv_repo.seed(
        make_venv(libs=[make_library(name="pandas", specification=">=2.0")])
    )[0]

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    built = uow.venv_repo.rows[stored.id]
    assert built.status is VenvStatus.COMPLETED
    assert built.error is None
    assert built.hash == expected_hash(stored.id, ["pandas>=2.0"])
    assert (venvs_dir / f"venv-{built.hash}").is_dir()
    assert not (venvs_dir / "builds" / f"venv-{stored.id}").exists()


async def test_build_passes_the_library_strings_to_the_provider(uow, uv_provider, venvs_dir, file_storage):
    stored = uow.venv_repo.seed(
        make_venv(
            libs=[
                make_library(name="pandas", specification=">=2.0"),
                make_library(name="numpy", specification=""),
            ]
        )
    )[0]

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    _, libs = uv_provider.apply_calls[0]
    assert libs == ("pandas>=2.0", "numpy")


async def test_build_installs_the_predefined_packages_into_the_final_venv(
    uow, uv_provider, venvs_dir
, file_storage):
    from manager import settings

    stored = uow.venv_repo.seed(make_venv())[0]

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    built = uow.venv_repo.rows[stored.id]
    venv_path, packages = uv_provider.install_local_calls[0]
    assert venv_path == venvs_dir / f"venv-{built.hash}"
    assert packages == settings.PREDEFINED_VENV_PACKAGES
    assert uv_provider.install_local_wheelhouses == [settings.PREDEFINED_WHEELHOUSE_DIR]


async def test_every_built_venv_gets_the_shared_packages_the_wrapper_and_tools_import(
    uow, uv_provider, venvs_dir, file_storage, monkeypatch
):
    """The wrapper imports dotdict and epicstaff_secrets in every run; the built-in tools
    import epicstaff_common and epicstaff_storage. A venv without one of them fails every
    execution (or every tool that uses it) with an ImportError."""
    from manager import settings

    # `venvs_dir` narrows the packages to keep the other tests small; this test needs the
    # service's own list, read before any test patched it.
    monkeypatch.setattr(settings, "PREDEFINED_VENV_PACKAGES", _SERVICE_PREDEFINED_VENV_PACKAGES)
    stored = uow.venv_repo.seed(make_venv())[0]

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    _, packages = uv_provider.install_local_calls[0]
    assert {"dotdict", "epicstaff-secrets", "epicstaff-common", "epicstaff-storage"} <= set(packages)


async def test_build_marks_the_venv_processing_before_it_starts(uow, uv_provider, venvs_dir, file_storage):
    stored = uow.venv_repo.seed(make_venv())[0]
    seen: list[VenvStatus] = []

    original_init_venv = uv_provider.init_venv

    async def record_then_init(venv_path):
        seen.append(uow.venv_repo.rows[stored.id].status)
        await original_init_venv(venv_path)

    uv_provider.init_venv = record_then_init

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    assert seen == [VenvStatus.PROCESSING]


async def test_an_unexpected_build_failure_records_the_generic_code_and_keeps_no_text(
    uow, uv_provider, venvs_dir, file_storage
):
    """The exception's own words can name paths and internals: they stay in the log."""
    stored = uow.venv_repo.seed(make_venv())[0]
    uv_provider.fail_apply = RuntimeError("/var/lib/sandbox/venvs/builds/venv-7 is read-only")

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    failed = uow.venv_repo.rows[stored.id]
    assert failed.status is VenvStatus.FAILED
    assert (failed.error_code, failed.error) == ("server_error", None)
    assert uv_provider.install_local_calls == []


async def test_a_uv_failure_keeps_its_text_naming_the_users_package(
    uow, uv_provider, venvs_dir, file_storage
):
    stored = uow.venv_repo.seed(make_venv(libs=[make_library(name="ghost-package")]))[0]
    uv_provider.fail_apply = PackageNotFoundError(package="ghost-package")

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    failed = uow.venv_repo.rows[stored.id]
    assert failed.status is VenvStatus.FAILED
    assert (failed.error_code, failed.error) == (
        "package_not_found",
        "Package 'ghost-package' does not exist.",
    )


def install_target(uv_provider):
    venv_path, _ = uv_provider.install_local_calls[0]
    return venv_path


async def test_build_reuses_an_existing_venv_directory_and_removes_the_staging_copy(
    uow, uv_provider, venvs_dir
, file_storage):
    stored = uow.venv_repo.seed(make_venv(libs=[make_library(name="pandas")]))[0]
    existing = venvs_dir / f"venv-{expected_hash(stored.id, ['pandas>=2.0'])}"
    existing.mkdir()
    (existing / "marker").write_text("kept")

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    assert (existing / "marker").read_text() == "kept"
    assert not (venvs_dir / "builds" / f"venv-{stored.id}").exists()
    assert install_target(uv_provider) == existing


async def test_build_removes_a_stale_staging_directory_first(uow, uv_provider, venvs_dir, file_storage):
    stored = uow.venv_repo.seed(make_venv())[0]
    stale = venvs_dir / "builds" / f"venv-{stored.id}"
    stale.mkdir()
    (stale / "junk").write_text("from a crashed build")

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    assert uow.venv_repo.rows[stored.id].status is VenvStatus.COMPLETED
    built = uow.venv_repo.rows[stored.id]
    assert not (venvs_dir / f"venv-{built.hash}" / "junk").exists()


async def test_build_by_id_resolves_the_venv(uow, uv_provider, venvs_dir, file_storage):
    stored = uow.venv_repo.seed(make_venv())[0]

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored.id)

    assert uow.venv_repo.rows[stored.id].status is VenvStatus.COMPLETED


async def test_build_by_id_raises_for_a_missing_venv(uow, uv_provider, venvs_dir, file_storage):
    with pytest.raises(VenvNotFoundError):
        await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(404)


async def test_build_pins_a_library_that_carries_an_explicit_version(uow, uv_provider, venvs_dir, file_storage):
    stored = uow.venv_repo.seed(
        make_venv(libs=[make_library(name="pandas", specification=">=2.0", version="2.1.0")])
    )[0]

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    _, libs = uv_provider.apply_calls[0]
    assert libs == ("pandas==2.1.0",)


async def test_build_records_the_version_the_resolver_installed(uow, uv_provider, venvs_dir, file_storage):
    stored = uow.venv_repo.seed(
        make_venv(libs=[make_library(name="pandas", specification=">=2.0")])
    )[0]
    uv_provider.resolved_versions = {"pandas": "2.2.3"}

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    built = uow.venv_repo.rows[stored.id]
    assert built.libs[0].version == "2.2.3"
    assert built.status is VenvStatus.COMPLETED


async def test_build_reads_the_resolved_versions_from_the_staging_lock_file(
    uow, uv_provider, venvs_dir
, file_storage):
    stored = uow.venv_repo.seed(make_venv(libs=[make_library(name="pandas")]))[0]
    seen: list = []
    uv_provider.read_resolved_versions = lambda venv_path: seen.append(venv_path) or {}

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    assert seen == [venvs_dir / "builds" / f"venv-{stored.id}"]


async def test_build_failure_leaves_the_declared_versions_alone(uow, uv_provider, venvs_dir, file_storage):
    stored = uow.venv_repo.seed(
        make_venv(libs=[make_library(name="pandas", specification=">=2.0")])
    )[0]
    uv_provider.resolved_versions = {"pandas": "2.2.3"}
    uv_provider.fail_apply = RuntimeError("uv pip compile failed")

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    assert uow.venv_repo.rows[stored.id].libs[0].version is None


async def test_a_failure_after_the_resolve_leaves_the_declared_libraries_alone(
    uow, uv_provider, venvs_dir
, file_storage):
    """The resolve succeeded but the venv did not: a stamped version and the `>=`
    specification derived from it would describe an environment that was never built."""
    stored = uow.venv_repo.seed(make_venv(libs=[make_library(name="pandas", specification="")]))[0]
    uv_provider.resolved_versions = {"pandas": "2.2.3"}
    uv_provider.fail_install_local = RuntimeError("pip install of the shared packages failed")

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    built = uow.venv_repo.rows[stored.id]
    assert built.status is VenvStatus.FAILED
    assert (built.libs[0].version, built.libs[0].specification) == (None, "")


async def test_build_stamps_a_specification_when_the_library_declared_none(
    uow, uv_provider, venvs_dir
, file_storage):
    stored = uow.venv_repo.seed(make_venv(libs=[make_library(name="pandas", specification="")]))[0]
    uv_provider.resolved_versions = {"pandas": "2.2.3"}

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    built = uow.venv_repo.rows[stored.id]
    assert (built.libs[0].version, built.libs[0].specification) == ("2.2.3", ">=2.2.3")


class CountingCustomLibraryRepository(FakeCustomLibraryRepository):
    """Counts the calls, so a return to one query per entry is visible."""

    def __init__(self) -> None:
        super().__init__()
        self.list_by_names_calls = 0

    async def list_by_names(self, scope, names):
        self.list_by_names_calls += 1
        return await super().list_by_names(scope, names)


class CountingWheelRepository(FakeWheelRepository):
    def __init__(self) -> None:
        super().__init__()
        self.list_by_library_ids_calls = 0

    async def list_by_library_ids(self, ids):
        self.list_by_library_ids_calls += 1
        return await super().list_by_library_ids(ids)


def publish(
    uow,
    file_storage,
    name: str,
    versions: dict[str, WheelStatus],
    *,
    scope: str | None = None,
) -> CustomLibrary:
    """A stored library whose versions are in the given states, with files to download."""
    library = uow.custom_library_repo.seed(CustomLibrary(name=name, scope=scope))[0]
    for index, (version, status) in enumerate(versions.items()):
        built = status is WheelStatus.COMPLETED
        wheel = uow.wheel_repo.seed(
            Wheel(
                library_id=library.id,
                source_filename=f"{name}-{version}.tar.gz",
                wheel_filename=(
                    f"{name.replace('-', '_')}-{version}-py3-none-any.whl" if built else None
                ),
                upload_sha256=f"{library.id}{index}".ljust(64, "0"),
                version=version if built else None,
                status=status,
            )
        )[0]
        if wheel.wheel_key is not None:
            file_storage.objects[wheel.wheel_key] = f"the {name} {version} wheel".encode()
    return library


def custom(name: str, specification: str = ""):
    return make_library(name=name, specification=specification, is_custom=True)


async def test_a_stored_library_is_downloaded_and_handed_to_the_resolver(
    uow, uv_provider, venvs_dir, file_storage
):
    publish(uow, file_storage, "acme-core", {"1.4.2": WheelStatus.COMPLETED})
    stored = uow.venv_repo.seed(make_venv(libs=[custom("acme-core", ">=1")]))[0]

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    assert uv_provider.wheelhouses[0] is not None
    assert uv_provider.wheelhouse_contents[0] == ["acme_core-1.4.2-py3-none-any.whl"]
    assert uow.venv_repo.rows[stored.id].status is VenvStatus.COMPLETED


async def test_every_built_version_reaches_the_wheelhouse(
    uow, uv_provider, venvs_dir, file_storage
):
    """The resolver applies the specification, so it is given the candidates."""
    publish(
        uow,
        file_storage,
        "acme-core",
        {"1.0.0": WheelStatus.COMPLETED, "2.0.0": WheelStatus.COMPLETED},
    )
    stored = uow.venv_repo.seed(make_venv(libs=[custom("acme-core", ">=1")]))[0]

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    assert uv_provider.wheelhouse_contents[0] == [
        "acme_core-1.0.0-py3-none-any.whl",
        "acme_core-2.0.0-py3-none-any.whl",
    ]


async def test_a_venv_of_ordinary_packages_is_given_no_wheelhouse(
    uow, uv_provider, venvs_dir, file_storage
):
    """Nothing is downloaded, and the resolver is not pointed at a directory that
    holds nothing."""
    stored = uow.venv_repo.seed(make_venv(libs=[make_library(name="requests")]))[0]

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    assert uv_provider.wheelhouses == [None]
    assert uv_provider.offline_flags == [False]
    assert file_storage.objects == {}


async def test_a_system_venv_is_built_offline_from_the_images_wheelhouse(
    uow, uv_provider, venvs_dir, file_storage, tmp_path, monkeypatch
):
    """The manager builds the system venvs at startup, which must succeed with no
    internet: their wheels ship in the image, and the index is never asked."""
    from manager import settings

    system_wheelhouse = tmp_path / "system_wheelhouse"
    system_wheelhouse.mkdir()
    (system_wheelhouse / "pdfplumber-0.11.10-py3-none-any.whl").write_bytes(b"PK")
    monkeypatch.setattr(settings, "SYSTEM_WHEELHOUSE_DIR", system_wheelhouse)
    stored = uow.venv_repo.seed(
        make_venv(
            name="file_extractor",
            system_key="file_extractor",
            libs=[make_library(name="pdfplumber", specification="==0.11.10")],
        )
    )[0]

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    assert uow.venv_repo.rows[stored.id].status is VenvStatus.COMPLETED
    assert uv_provider.offline_flags == [True]
    assert uv_provider.wheelhouses == [system_wheelhouse]
    assert file_storage.objects == {}


async def test_the_wheelhouse_does_not_outlive_the_build(
    uow, uv_provider, venvs_dir, file_storage
):
    """It is a temporary directory and not a cache: a cache is another place a deleted
    wheel could still be installed from."""
    publish(uow, file_storage, "acme-core", {"1.4.2": WheelStatus.COMPLETED})
    stored = uow.venv_repo.seed(make_venv(libs=[custom("acme-core")]))[0]

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    assert not uv_provider.wheelhouses[0].exists()


async def test_every_library_of_a_venv_is_resolved_in_two_queries(
    uv_provider, venvs_dir, file_storage
):
    """One query per entry would be four here, on a tick that runs every five seconds."""
    libraries = CountingCustomLibraryRepository()
    wheels = CountingWheelRepository()
    uow = FakeUnitOfWork(custom_library_repo=libraries, wheel_repo=wheels)
    for name in ("acme-core", "acme-tools", "acme-extra"):
        publish(uow, file_storage, name, {"1.0.0": WheelStatus.COMPLETED})
    stored = uow.venv_repo.seed(
        make_venv(
            libs=[custom("acme-core"), custom("acme-tools"), custom("acme-extra"),
                  make_library(name="requests")]
        )
    )[0]

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    assert libraries.list_by_names_calls == 1
    assert wheels.list_by_library_ids_calls == 1


async def test_a_venv_waits_while_a_version_it_needs_is_still_being_built(
    uow, uv_provider, venvs_dir, file_storage
):
    publish(uow, file_storage, "acme-core", {"1.4.2": WheelStatus.PROCESSING})
    stored = uow.venv_repo.seed(make_venv(libs=[custom("acme-core")]))[0]

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    waiting = uow.venv_repo.rows[stored.id]
    assert waiting.status is VenvStatus.WAITING
    assert waiting.error is None
    assert uv_provider.apply_calls == []
    # Written once, not marked `processing` first and corrected after: a venv that is
    # only waiting would otherwise be rewritten twice on every five second tick.
    assert uow.commits == 1


async def test_a_waiting_venv_builds_once_the_version_is_there(
    uow, uv_provider, venvs_dir, file_storage
):
    """What makes waiting worth having: the next tick finishes it with no user action."""
    library = publish(uow, file_storage, "acme-core", {"1.4.2": WheelStatus.PROCESSING})
    stored = uow.venv_repo.seed(make_venv(libs=[custom("acme-core")]))[0]
    orchestrator = VenvBuildOrchestrator(uow, uv_provider, file_storage)
    await orchestrator.build(stored)

    wheel = (await uow.wheel_repo.list(library.id))[0]
    wheel.mark_as_completed("1.4.2", "acme_core-1.4.2-py3-none-any.whl")
    await uow.wheel_repo.update(wheel)
    file_storage.objects[wheel.wheel_key] = b"the wheel"
    await orchestrator.build(stored.id)

    assert uow.venv_repo.rows[stored.id].status is VenvStatus.COMPLETED


async def test_a_venv_fails_when_the_library_has_no_built_version_and_none_coming(
    uow, uv_provider, venvs_dir, file_storage
):
    publish(uow, file_storage, "acme-core", {"1.4.2": WheelStatus.FAILED})
    stored = uow.venv_repo.seed(make_venv(libs=[custom("acme-core")]))[0]

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    failed = uow.venv_repo.rows[stored.id]
    assert failed.status is VenvStatus.FAILED
    assert (failed.error_code, failed.error) == ("custom_library_not_published", None)


async def test_a_venv_fails_when_it_names_a_library_nobody_stored(
    uow, uv_provider, venvs_dir, file_storage
):
    stored = uow.venv_repo.seed(make_venv(libs=[custom("never-uploaded")]))[0]

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    failed = uow.venv_repo.rows[stored.id]
    assert failed.status is VenvStatus.FAILED
    assert (failed.error_code, failed.error) == ("custom_library_name_not_found", None)


async def test_a_venv_refused_before_the_build_is_never_marked_processing(
    uow, uv_provider, venvs_dir, file_storage
):
    """Nothing was started, so nothing claims to be in progress."""
    stored = uow.venv_repo.seed(make_venv(libs=[custom("never-uploaded")]))[0]

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    assert uv_provider.init_venv_calls == []


async def test_a_venv_installs_the_library_of_its_own_scope(
    uow, uv_provider, venvs_dir, file_storage
):
    """Two tenants may each store an `acme-core`; a venv gets its own tenant's."""
    publish(uow, file_storage, "acme-core", {"9.9.9": WheelStatus.COMPLETED}, scope="org-2")
    publish(uow, file_storage, "acme-core", {"1.4.2": WheelStatus.COMPLETED}, scope="org-1")
    stored = uow.venv_repo.seed(make_venv(scope="org-1", libs=[custom("acme-core")]))[0]

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    assert uv_provider.wheelhouse_contents[0] == ["acme_core-1.4.2-py3-none-any.whl"]


async def test_a_venv_does_not_find_a_library_of_another_scope(
    uow, uv_provider, venvs_dir, file_storage
):
    publish(uow, file_storage, "acme-core", {"1.4.2": WheelStatus.COMPLETED}, scope="org-2")
    stored = uow.venv_repo.seed(make_venv(scope="org-1", libs=[custom("acme-core")]))[0]

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    assert uow.venv_repo.rows[stored.id].status is VenvStatus.FAILED
    assert uv_provider.apply_calls == []


async def test_prepare_builds_a_venv_that_is_not_built(uow, uv_provider, venvs_dir, file_storage):
    stored = uow.venv_repo.seed(make_venv())[0]

    venv = await VenvBuildOrchestrator(uow, uv_provider, file_storage).prepare(stored)

    assert venv.status is VenvStatus.COMPLETED
    assert (venvs_dir / f"venv-{venv.hash}").is_dir()


async def test_prepare_only_refreshes_the_predefined_packages_of_a_built_venv(
    uow, uv_provider, venvs_dir, file_storage
):
    from manager import settings

    (venvs_dir / "venv-1abc").mkdir(parents=True)
    stored = uow.venv_repo.seed(make_venv(status=VenvStatus.COMPLETED, hash="1abc"))[0]

    venv = await VenvBuildOrchestrator(uow, uv_provider, file_storage).prepare(stored)

    assert (venv.status, venv.hash) == (VenvStatus.COMPLETED, "1abc")
    assert uv_provider.apply_calls == []
    assert uv_provider.install_local_calls == [
        (venvs_dir / "venv-1abc", settings.PREDEFINED_VENV_PACKAGES)
    ]


async def test_prepare_rebuilds_a_built_venv_whose_directory_is_gone(
    uow, uv_provider, venvs_dir, file_storage
):
    stored = uow.venv_repo.seed(make_venv(status=VenvStatus.COMPLETED, hash="1gone"))[0]

    venv = await VenvBuildOrchestrator(uow, uv_provider, file_storage).prepare(stored)

    assert venv.status is VenvStatus.COMPLETED
    assert (venvs_dir / f"venv-{venv.hash}").is_dir()
    assert len(uv_provider.apply_calls) == 1


async def test_prepare_returns_a_venv_that_failed_to_build_as_failed(
    uow, uv_provider, venvs_dir, file_storage
):
    uv_provider.fail_apply = RuntimeError("index unreachable")
    stored = uow.venv_repo.seed(make_venv())[0]

    venv = await VenvBuildOrchestrator(uow, uv_provider, file_storage).prepare(stored)

    assert venv.status is VenvStatus.FAILED


async def test_the_builder_does_not_build_a_venv_stopped_since_it_was_listed(
    uow, uv_provider, venvs_dir, file_storage
):
    # The copy the builder's tick read, before the venv was stopped.
    listed = uow.venv_repo.seed(make_venv(libs=[make_library(name="pandas")]))[0]
    uow.venv_repo.rows[listed.id] = listed.model_copy(update={"status": VenvStatus.STOPPED})

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(listed)

    assert uow.venv_repo.rows[listed.id].status is VenvStatus.STOPPED
    assert uv_provider.apply_calls == []


async def test_the_builder_skips_a_venv_removed_since_it_was_listed(
    uow, uv_provider, venvs_dir, file_storage
):
    listed = uow.venv_repo.seed(make_venv(libs=[make_library(name="pandas")]))[0]
    uow.venv_repo.rows.pop(listed.id)

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(listed)

    assert uv_provider.apply_calls == []


async def test_a_build_called_off_while_it_runs_is_stopped_and_leaves_no_staging(
    uow, uv_provider, venvs_dir, file_storage
):
    stored = uow.venv_repo.seed(make_venv(libs=[make_library(name="pandas")]))[0]
    builds = RunningVenvBuilds()
    resolving = asyncio.Event()

    async def apply_until_cancelled(venv_path, *libs, wheelhouse=None, offline=False):
        resolving.set()
        await asyncio.Event().wait()

    uv_provider.apply = apply_until_cancelled
    building = asyncio.create_task(
        VenvBuildOrchestrator(uow, uv_provider, file_storage, running_builds=builds).build(stored)
    )
    await resolving.wait()

    # What stops a deleted venv first moves it out of its organization's scope.
    uow.venv_repo.rows[stored.id] = uow.venv_repo.rows[stored.id].model_copy(
        update={"scope": "recycle-bin:5"}
    )
    assert await builds.stop(stored.id) is True
    await building

    stopped = uow.venv_repo.rows[stored.id]
    assert stopped.status is VenvStatus.STOPPED
    assert stopped.scope == "recycle-bin:5"
    assert not (venvs_dir / "builds" / f"venv-{stored.id}").exists()


def apply_that_never_ends(uv_provider) -> dict[str, asyncio.Event]:
    """Make uv hang; the events say when it started and when it was killed."""
    events = {"resolving": asyncio.Event(), "killed": asyncio.Event()}

    async def apply(venv_path, *libs, wheelhouse=None, offline=False):
        events["resolving"].set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            events["killed"].set()
            raise

    uv_provider.apply = apply
    return events


async def test_a_build_past_the_timeout_is_killed_and_the_venv_failed_not_stopped(
    uow, uv_provider, venvs_dir, file_storage, monkeypatch
):
    monkeypatch.setattr(_manager_settings, "VENV_BUILD_TIMEOUT", 0.05)
    stored = uow.venv_repo.seed(make_venv(libs=[make_library(name="hangs")]))[0]
    events = apply_that_never_ends(uv_provider)

    # Bounded, so a timeout that is ignored fails the test instead of hanging the suite.
    await asyncio.wait_for(
        VenvBuildOrchestrator(
            uow, uv_provider, file_storage, running_builds=RunningVenvBuilds()
        ).build(stored),
        timeout=5,
    )

    failed = uow.venv_repo.rows[stored.id]
    assert failed.status is VenvStatus.FAILED
    assert failed.error_code == "build_timeout"
    assert events["killed"].is_set()


async def test_without_a_timeout_a_long_build_runs_to_its_end(
    uow, uv_provider, venvs_dir, file_storage, monkeypatch
):
    monkeypatch.setattr(_manager_settings, "VENV_BUILD_TIMEOUT", None)
    stored = uow.venv_repo.seed(make_venv(libs=[make_library(name="pandas")]))[0]
    apply = uv_provider.apply

    async def slow_apply(venv_path, *libs, wheelhouse=None, offline=False):
        await asyncio.sleep(0.2)
        await apply(venv_path, *libs, wheelhouse=wheelhouse, offline=offline)

    uv_provider.apply = slow_apply

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    assert uow.venv_repo.rows[stored.id].status is VenvStatus.COMPLETED


async def test_a_build_stopped_before_the_timeout_is_stopped_not_failed(
    uow, uv_provider, venvs_dir, file_storage, monkeypatch
):
    monkeypatch.setattr(_manager_settings, "VENV_BUILD_TIMEOUT", 60)
    stored = uow.venv_repo.seed(make_venv(libs=[make_library(name="pandas")]))[0]
    events = apply_that_never_ends(uv_provider)
    builds = RunningVenvBuilds()
    building = asyncio.create_task(
        VenvBuildOrchestrator(uow, uv_provider, file_storage, running_builds=builds).build(stored)
    )
    await events["resolving"].wait()

    assert await builds.stop(stored.id) is True
    await building

    assert uow.venv_repo.rows[stored.id].status is VenvStatus.STOPPED
    assert events["killed"].is_set()


async def test_cancelling_the_builder_under_a_timeout_kills_uv_and_leaves_the_venv_alone(
    uow, uv_provider, venvs_dir, file_storage, monkeypatch
):
    """The manager shutting down is not a client's stop: nothing is recorded."""
    monkeypatch.setattr(_manager_settings, "VENV_BUILD_TIMEOUT", 60)
    stored = uow.venv_repo.seed(make_venv(libs=[make_library(name="pandas")]))[0]
    events = apply_that_never_ends(uv_provider)
    building = asyncio.create_task(
        VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)
    )
    await events["resolving"].wait()

    building.cancel()
    with pytest.raises(asyncio.CancelledError):
        await building

    # Already killed when the builder ends: shutdown must not leave uv behind.
    assert events["killed"].is_set()

    assert uow.venv_repo.rows[stored.id].status is VenvStatus.PROCESSING


async def test_a_build_keeps_the_scope_and_name_a_client_set_while_it_ran(
    uow, uv_provider, venvs_dir, file_storage
):
    stored = uow.venv_repo.seed(make_venv(name="data", libs=[make_library(name="pandas")]))[0]
    apply = uv_provider.apply

    async def apply_while_the_venv_moves(venv_path, *libs, wheelhouse=None, offline=False):
        # A delete moves the venv to the recycle bin while uv runs.
        uow.venv_repo.rows[stored.id] = uow.venv_repo.rows[stored.id].model_copy(
            update={"scope": "recycle-bin:5", "name": "data-2"}
        )
        await apply(venv_path, *libs, wheelhouse=wheelhouse, offline=offline)

    uv_provider.apply = apply_while_the_venv_moves

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    built = uow.venv_repo.rows[stored.id]
    assert built.status is VenvStatus.COMPLETED
    assert built.scope == "recycle-bin:5"
    assert built.name == "data-2"


def give_other_libraries(uow, venv_id: int) -> None:
    """What a client's save of new libraries leaves in the row."""
    row = uow.venv_repo.rows[venv_id]
    row.set_libs([make_library(name="numpy")])
    uow.venv_repo.rows[venv_id] = row


async def test_the_builder_leaves_a_venv_given_other_libraries_since_it_was_listed(
    uow, uv_provider, venvs_dir, file_storage
):
    listed = uow.venv_repo.seed(make_venv(libs=[make_library(name="pandas")]))[0]
    give_other_libraries(uow, listed.id)

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(listed)

    row = uow.venv_repo.rows[listed.id]
    assert [library.name for library in row.libs] == ["numpy"]
    assert row.status is VenvStatus.DECLARED
    assert uv_provider.apply_calls == []


@pytest.mark.parametrize(
    "step",
    [
        pytest.param("apply", id="before-the-venv-is-moved-into-place"),
        pytest.param("install_local", id="after-the-venv-is-moved-into-place"),
    ],
)
async def test_libraries_saved_while_the_venv_builds_are_kept_for_the_next_build(
    uow, uv_provider, venvs_dir, file_storage, step
):
    stored = uow.venv_repo.seed(make_venv(libs=[make_library(name="pandas")]))[0]
    original = getattr(uv_provider, step)

    async def save_other_libraries_first(*args, **kwargs):
        give_other_libraries(uow, stored.id)
        return await original(*args, **kwargs)

    setattr(uv_provider, step, save_other_libraries_first)

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    row = uow.venv_repo.rows[stored.id]
    assert [(library.name, library.version) for library in row.libs] == [("numpy", None)]
    assert row.status is VenvStatus.DECLARED
    assert not (venvs_dir / "builds" / f"venv-{stored.id}").exists()


async def test_an_edit_that_keeps_the_requirements_survives_the_build_it_lands_in(
    uow, uv_provider, venvs_dir, file_storage
):
    stored = uow.venv_repo.seed(
        make_venv(libs=[make_library(name="pandas"), make_library(name="numpy")])
    )[0]
    uv_provider.resolved_versions = {"pandas": "2.2.3", "numpy": "2.1.0"}
    apply = uv_provider.apply

    async def edit_while_uv_runs(*args, **kwargs):
        row = uow.venv_repo.rows[stored.id]
        row.set_libs([make_library(name="numpy"), make_library(name="pandas", description="frames")])
        await apply(*args, **kwargs)

    uv_provider.apply = edit_while_uv_runs

    await VenvBuildOrchestrator(uow, uv_provider, file_storage).build(stored)

    row = uow.venv_repo.rows[stored.id]
    assert row.status is VenvStatus.COMPLETED
    assert [(library.name, library.description, library.version) for library in row.libs] == [
        ("numpy", None, "2.1.0"),
        ("pandas", "frames", "2.2.3"),
    ]


async def test_new_libraries_call_off_the_build_and_leave_the_venv_to_be_built_again(
    uow, uv_provider, venvs_dir, file_storage
):
    stored = uow.venv_repo.seed(make_venv(libs=[make_library(name="pandas")]))[0]
    builds = RunningVenvBuilds()
    resolving = asyncio.Event()

    async def apply_until_cancelled(venv_path, *libs, wheelhouse=None, offline=False):
        resolving.set()
        await asyncio.Event().wait()

    uv_provider.apply = apply_until_cancelled
    building = asyncio.create_task(
        VenvBuildOrchestrator(uow, uv_provider, file_storage, running_builds=builds).build(stored)
    )
    await resolving.wait()

    await VenvCRUDOrchestrator(uow, builds).update(
        stored.id, name=None, libs=[make_library(name="numpy")]
    )
    # Bounded: a build nobody calls off would wait in uv forever.
    await asyncio.wait_for(building, timeout=5)

    row = uow.venv_repo.rows[stored.id]
    assert [library.name for library in row.libs] == ["numpy"]
    assert row.status is VenvStatus.DECLARED
    assert not (venvs_dir / "builds" / f"venv-{stored.id}").exists()
