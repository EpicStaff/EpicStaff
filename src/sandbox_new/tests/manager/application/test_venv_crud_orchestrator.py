"""Behavior of the venv CRUD orchestrator.

The commit assertions matter as much as the return values: an operation that raises
must leave the unit of work uncommitted.
"""

import pytest

from manager.application.orchestrators import VenvCRUDOrchestrator
from manager.application.venv_builds import RunningVenvBuilds
from manager.domain.enums import VenvStatus
from manager.domain.errors import SystemVenvProtectedError, VenvNotFoundError
from manager.domain.models import SYSTEM_VENV_LIBS
from tests.builders import make_library, make_venv


async def test_create_stores_a_declared_venv_and_commits(uow):
    orchestrator = VenvCRUDOrchestrator(uow)

    venv = await orchestrator.create("data", [make_library(name="pandas")])

    assert venv.id is not None
    assert venv.status is VenvStatus.DECLARED
    assert uow.venv_repo.rows[venv.id].name == "data"
    assert uow.commits == 1


async def test_retrieve_returns_the_stored_venv(uow):
    stored = uow.venv_repo.seed(make_venv(name="data"))[0]

    assert (await VenvCRUDOrchestrator(uow).retrieve(stored.id)).name == "data"


async def test_retrieve_raises_for_a_missing_venv(uow):
    with pytest.raises(VenvNotFoundError):
        await VenvCRUDOrchestrator(uow).retrieve(404)


async def test_update_renames_without_touching_the_libraries(uow):
    stored = uow.venv_repo.seed(
        make_venv(name="old", libs=[make_library(name="pandas")], status=VenvStatus.COMPLETED)
    )[0]

    venv = await VenvCRUDOrchestrator(uow).update(stored.id, name="new", libs=None)

    assert venv.name == "new"
    assert [lib.name for lib in venv.libs] == ["pandas"]
    assert venv.status is VenvStatus.COMPLETED
    assert uow.commits == 1


async def test_update_of_libraries_returns_the_venv_to_declared(uow):
    stored = uow.venv_repo.seed(
        make_venv(status=VenvStatus.FAILED, error="uv blew up", hash="1abc")
    )[0]

    venv = await VenvCRUDOrchestrator(uow).update(
        stored.id, name=None, libs=[make_library(name="numpy")]
    )

    assert [lib.name for lib in venv.libs] == ["numpy"]
    assert venv.status is VenvStatus.DECLARED
    assert venv.error is None
    assert uow.venv_repo.rows[stored.id].status is VenvStatus.DECLARED


async def test_update_with_nothing_to_change_leaves_the_venv_alone(uow):
    stored = uow.venv_repo.seed(make_venv(name="data", status=VenvStatus.COMPLETED))[0]

    venv = await VenvCRUDOrchestrator(uow).update(stored.id, name=None, libs=None)

    assert venv.name == "data"
    assert venv.status is VenvStatus.COMPLETED


async def test_update_of_a_missing_venv_raises_and_does_not_commit(uow):
    with pytest.raises(VenvNotFoundError):
        await VenvCRUDOrchestrator(uow).update(404, name="new", libs=None)
    assert uow.commits == 0


async def test_remove_deletes_the_venv_and_commits(uow):
    stored = uow.venv_repo.seed(make_venv())[0]

    await VenvCRUDOrchestrator(uow).remove(stored.id)

    assert stored.id not in uow.venv_repo.rows
    assert uow.commits == 1


async def test_remove_of_a_missing_venv_raises_and_does_not_commit(uow):
    with pytest.raises(VenvNotFoundError):
        await VenvCRUDOrchestrator(uow).remove(404)
    assert uow.commits == 0


async def test_list_returns_every_venv_with_the_total(uow):
    uow.venv_repo.seed(make_venv(name="a"), make_venv(name="b"), make_venv(name="c"))

    venvs, total = await VenvCRUDOrchestrator(uow).list()

    assert [venv.name for venv in venvs] == ["a", "b", "c"]
    assert total == 3


async def test_list_restricted_to_ids(uow):
    first, _, third = uow.venv_repo.seed(
        make_venv(name="a"), make_venv(name="b"), make_venv(name="c")
    )

    venvs, total = await VenvCRUDOrchestrator(uow).list(ids=[first.id, third.id])

    assert [venv.name for venv in venvs] == ["a", "c"]
    assert total == 2


async def test_list_with_an_empty_id_set_matches_nothing(uow):
    uow.venv_repo.seed(make_venv(name="a"))

    assert await VenvCRUDOrchestrator(uow).list(ids=[]) == ([], 0)


async def test_list_count_is_the_total_before_paging(uow):
    uow.venv_repo.seed(make_venv(name="a"), make_venv(name="b"), make_venv(name="c"))

    venvs, total = await VenvCRUDOrchestrator(uow).list(limit=1, offset=1)

    assert [venv.name for venv in venvs] == ["b"]
    assert total == 3


async def test_declare_system_creates_the_default_venv_without_libraries(uow):
    venv = await VenvCRUDOrchestrator(uow).declare_system("default")

    stored = uow.venv_repo.rows[venv.id]
    assert (stored.name, stored.system_key, stored.libs) == ("default", "default", [])
    assert uow.commits == 1


async def test_create_never_stores_a_system_venv(uow):
    venv = await VenvCRUDOrchestrator(uow).create("default", [])

    assert uow.venv_repo.rows[venv.id].system_key is None


async def test_create_stores_the_scope(uow):
    venv = await VenvCRUDOrchestrator(uow).create("data", [], scope="org-1")

    assert uow.venv_repo.rows[venv.id].scope == "org-1"


async def test_update_of_the_scope_alone_does_not_rebuild(uow):
    """The scope says where custom libraries are looked up, not what was built."""
    stored = uow.venv_repo.seed(make_venv(status=VenvStatus.COMPLETED, hash="1abc"))[0]

    venv = await VenvCRUDOrchestrator(uow).update(stored.id, name=None, libs=None, scope="org-1")

    assert venv.scope == "org-1"
    assert venv.status is VenvStatus.COMPLETED


async def test_declare_system_stores_the_pinned_libraries_under_its_key(uow):
    venv = await VenvCRUDOrchestrator(uow).declare_system("file_extractor")

    stored = uow.venv_repo.rows[venv.id]
    assert stored.system_key == "file_extractor"
    assert stored.libs == SYSTEM_VENV_LIBS["file_extractor"]
    assert stored.status is VenvStatus.DECLARED
    assert uow.commits == 1


async def test_declare_system_leaves_a_built_venv_with_the_same_pins_alone(uow):
    """A restart must not rebuild a working venv."""
    built_libs = [
        library.with_resolved_version(library.specification.removeprefix("=="))
        for library in SYSTEM_VENV_LIBS["file_extractor"]
    ]
    stored = uow.venv_repo.seed(
        make_venv(
            name="file_extractor",
            libs=built_libs,
            status=VenvStatus.COMPLETED,
            hash="1abc",
            system_key="file_extractor",
        )
    )[0]

    venv = await VenvCRUDOrchestrator(uow).declare_system("file_extractor")

    assert venv.id == stored.id
    assert uow.venv_repo.rows[stored.id].status is VenvStatus.COMPLETED
    assert uow.commits == 0


async def test_declare_system_redeclares_a_venv_whose_pins_changed(uow):
    stored = uow.venv_repo.seed(
        make_venv(
            name="file_extractor",
            libs=[make_library(name="pdfplumber", specification="==0.11.0")],
            status=VenvStatus.COMPLETED,
            hash="1abc",
            system_key="file_extractor",
        )
    )[0]

    await VenvCRUDOrchestrator(uow).declare_system("file_extractor")

    row = uow.venv_repo.rows[stored.id]
    assert row.libs == SYSTEM_VENV_LIBS["file_extractor"]
    assert row.status is VenvStatus.DECLARED
    assert uow.commits == 1


async def test_declare_system_redeclares_a_venv_that_failed_to_build(uow):
    stored = uow.venv_repo.seed(
        make_venv(
            name="file_extractor",
            libs=SYSTEM_VENV_LIBS["file_extractor"],
            status=VenvStatus.FAILED,
            error="index unreachable",
            system_key="file_extractor",
        )
    )[0]

    await VenvCRUDOrchestrator(uow).declare_system("file_extractor")

    assert uow.venv_repo.rows[stored.id].status is VenvStatus.DECLARED
    assert uow.commits == 1


async def test_declare_system_ignores_a_tenant_venv_of_that_name(uow):
    tenant = uow.venv_repo.seed(make_venv(name="file_extractor"))[0]

    venv = await VenvCRUDOrchestrator(uow).declare_system("file_extractor")

    assert venv.id != tenant.id
    assert uow.venv_repo.rows[tenant.id].system_key is None


@pytest.mark.parametrize("system_key", list(SYSTEM_VENV_LIBS))
async def test_update_of_a_system_venv_is_refused_and_not_committed(uow, system_key):
    stored = uow.venv_repo.seed(make_venv(name=system_key, system_key=system_key))[0]

    with pytest.raises(SystemVenvProtectedError):
        await VenvCRUDOrchestrator(uow).update(
            stored.id, name="renamed", libs=[make_library(name="numpy")]
        )
    assert uow.venv_repo.rows[stored.id].name == system_key
    assert uow.venv_repo.rows[stored.id].libs == []
    assert uow.commits == 0


@pytest.mark.parametrize("system_key", list(SYSTEM_VENV_LIBS))
async def test_remove_of_a_system_venv_is_refused_and_not_committed(uow, system_key):
    stored = uow.venv_repo.seed(make_venv(name=system_key, system_key=system_key))[0]

    with pytest.raises(SystemVenvProtectedError):
        await VenvCRUDOrchestrator(uow).remove(stored.id)
    assert stored.id in uow.venv_repo.rows
    assert uow.commits == 0


@pytest.mark.parametrize("waiting", [VenvStatus.DECLARED, VenvStatus.WAITING])
async def test_stop_build_stops_a_venv_that_waits_to_be_built(uow, waiting):
    stored = uow.venv_repo.seed(make_venv(status=waiting))[0]

    stopped = await VenvCRUDOrchestrator(uow).stop_build(stored.id)

    assert stopped.status is VenvStatus.STOPPED
    assert uow.venv_repo.rows[stored.id].status is VenvStatus.STOPPED
    assert uow.commits == 1


@pytest.mark.parametrize("settled", [VenvStatus.COMPLETED, VenvStatus.FAILED, VenvStatus.STOPPED])
async def test_stop_build_leaves_a_venv_that_does_not_wait_as_it_is(uow, settled):
    stored = uow.venv_repo.seed(make_venv(status=settled))[0]

    result = await VenvCRUDOrchestrator(uow).stop_build(stored.id)

    assert result.status is settled
    assert uow.commits == 0


async def test_stop_build_of_a_missing_venv_raises(uow):
    with pytest.raises(VenvNotFoundError):
        await VenvCRUDOrchestrator(uow).stop_build(404)


@pytest.mark.parametrize("system_key", list(SYSTEM_VENV_LIBS))
async def test_stop_build_of_a_system_venv_is_refused(uow, system_key):
    stored = uow.venv_repo.seed(make_venv(name=system_key, system_key=system_key))[0]

    with pytest.raises(SystemVenvProtectedError):
        await VenvCRUDOrchestrator(uow).stop_build(stored.id)
    assert uow.venv_repo.rows[stored.id].status is VenvStatus.DECLARED
    assert uow.commits == 0


async def test_a_stopped_venv_is_declared_again_when_its_libraries_are_set(uow):
    stored = uow.venv_repo.seed(make_venv(status=VenvStatus.STOPPED))[0]

    await VenvCRUDOrchestrator(uow).update(stored.id, name=None, libs=[make_library(name="numpy")])

    assert uow.venv_repo.rows[stored.id].status is VenvStatus.DECLARED


BUILT_LIBS = [
    make_library(name="pandas", specification=">=2.0", version="2.1.0", description="frames"),
    make_library(name="requests", specification=">=2.0", version="2.31.0"),
]


@pytest.mark.parametrize(
    ("status", "libs", "declared"),
    [
        pytest.param(VenvStatus.COMPLETED, BUILT_LIBS, False, id="the-list-sent-back"),
        pytest.param(VenvStatus.COMPLETED, BUILT_LIBS[::-1], False, id="another-order"),
        pytest.param(
            VenvStatus.COMPLETED,
            [BUILT_LIBS[0].model_copy(update={"description": "tables"}), BUILT_LIBS[1]],
            False,
            id="another-description",
        ),
        pytest.param(
            VenvStatus.COMPLETED,
            [make_library(name="pandas", specification=">=2.0,<3", version="2.1.0"), BUILT_LIBS[1]],
            False,
            id="a-specification-the-version-already-meets",
        ),
        pytest.param(
            VenvStatus.COMPLETED,
            [make_library(name="pandas", specification=">=2.0"), BUILT_LIBS[1]],
            True,
            id="a-version-cleared",
        ),
        pytest.param(
            VenvStatus.COMPLETED,
            [make_library(name="pandas", specification=">=2.0", version="2.2.0"), BUILT_LIBS[1]],
            True,
            id="another-version",
        ),
        pytest.param(
            VenvStatus.COMPLETED,
            [BUILT_LIBS[0].model_copy(update={"is_custom": True}), BUILT_LIBS[1]],
            True,
            id="from-a-custom-library",
        ),
        pytest.param(
            VenvStatus.COMPLETED,
            [*BUILT_LIBS, make_library(name="numpy")],
            True,
            id="a-library-added",
        ),
        pytest.param(VenvStatus.FAILED, BUILT_LIBS, True, id="the-last-build-failed"),
        pytest.param(VenvStatus.STOPPED, BUILT_LIBS, True, id="the-last-build-was-stopped"),
    ],
)
async def test_update_rebuilds_only_when_the_requirements_change(uow, status, libs, declared):
    stored = uow.venv_repo.seed(make_venv(libs=BUILT_LIBS, status=status, hash="1abc"))[0]

    venv = await VenvCRUDOrchestrator(uow).update(stored.id, name=None, libs=libs)

    row = uow.venv_repo.rows[stored.id]
    assert row.libs == libs
    assert row.status is (VenvStatus.DECLARED if declared else status)
    assert venv.status is row.status


class CancelRecorder(RunningVenvBuilds):
    """A record of running builds that remembers which venvs were called off."""

    def __init__(self):
        super().__init__()
        self.cancelled: list[int] = []

    def cancel(self, venv_id: int) -> bool:
        self.cancelled.append(venv_id)
        return True


@pytest.mark.parametrize(
    ("name", "libs", "cancelled"),
    [
        pytest.param(None, [make_library(name="numpy")], True, id="new-libraries"),
        pytest.param(None, BUILT_LIBS, False, id="the-same-libraries"),
        pytest.param("renamed", None, False, id="a-rename"),
    ],
)
async def test_update_calls_off_the_build_only_for_new_requirements(uow, name, libs, cancelled):
    stored = uow.venv_repo.seed(make_venv(libs=BUILT_LIBS, status=VenvStatus.PROCESSING))[0]
    builds = CancelRecorder()

    await VenvCRUDOrchestrator(uow, builds).update(stored.id, name=name, libs=libs)

    assert builds.cancelled == ([stored.id] if cancelled else [])


class StopRecorder(RunningVenvBuilds):
    """A record of running builds that remembers which venvs a stop was asked for."""

    def __init__(self, running: set[int]):
        super().__init__()
        self.running = running
        self.stopped: list[int] = []

    async def stop(self, venv_id: int) -> bool:
        self.stopped.append(venv_id)
        return venv_id in self.running


async def test_stop_build_calls_off_a_build_in_progress(uow):
    stored = uow.venv_repo.seed(make_venv(status=VenvStatus.PROCESSING))[0]
    builds = StopRecorder(running={stored.id})

    await VenvCRUDOrchestrator(uow, builds).stop_build(stored.id)

    assert builds.stopped == [stored.id]


async def test_stop_build_marks_a_processing_venv_with_no_build_running_as_stopped(uow):
    # A restart left it processing: no build of it runs any more.
    stored = uow.venv_repo.seed(make_venv(status=VenvStatus.PROCESSING))[0]

    result = await VenvCRUDOrchestrator(uow, StopRecorder(running=set())).stop_build(stored.id)

    assert result.status is VenvStatus.STOPPED


async def test_remove_calls_off_the_build_before_it_deletes(uow):
    stored = uow.venv_repo.seed(make_venv(status=VenvStatus.PROCESSING))[0]
    builds = StopRecorder(running={stored.id})

    await VenvCRUDOrchestrator(uow, builds).remove(stored.id)

    assert builds.stopped == [stored.id]
    assert stored.id not in uow.venv_repo.rows


@pytest.mark.parametrize("system_key", list(SYSTEM_VENV_LIBS))
async def test_remove_of_a_system_venv_stops_no_build(uow, system_key):
    stored = uow.venv_repo.seed(make_venv(name=system_key, system_key=system_key))[0]
    builds = StopRecorder(running={stored.id})

    with pytest.raises(SystemVenvProtectedError):
        await VenvCRUDOrchestrator(uow, builds).remove(stored.id)
    assert builds.stopped == []
