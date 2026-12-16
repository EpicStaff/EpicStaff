"""Responses of the venv controller.

Mostly 2XX: error mapping would need a case per handler and every one of them costs a
live HTTP test server. The rejections covered here are the library invariants, because
they are the only validation that happens after the body has already been parsed.
"""

from datetime import UTC, datetime

import pytest
from litestar import status_codes

from manager.application.ports import errors as port_errors
from manager.domain import errors
from manager.domain.enums import VenvStatus
from tests.builders import make_library, make_venv


def test_list_returns_the_paging_envelope(client, venv_repository):
    venv_repository.seed(make_venv(name="a"), make_venv(name="b"))

    response = client.get("/venvs")

    assert response.status_code == status_codes.HTTP_200_OK
    body = response.json()
    assert body["count"] == 2
    assert body["limit"] == 0
    assert body["offset"] == 0
    assert [venv["name"] for venv in body["result"]] == ["a", "b"]


def test_list_applies_ids_limit_and_offset(client, venv_repository):
    first, second, third = venv_repository.seed(
        make_venv(name="a"), make_venv(name="b"), make_venv(name="c")
    )

    response = client.get(
        "/venvs", params={"ids": [first.id, second.id, third.id], "limit": 1, "offset": 1}
    )

    assert response.status_code == status_codes.HTTP_200_OK
    body = response.json()
    assert body["count"] == 3
    assert body["limit"] == 1
    assert body["offset"] == 1
    assert [venv["name"] for venv in body["result"]] == ["b"]


def test_list_keeps_the_venvs_whose_name_contains_the_search(client, venv_repository):
    venv_repository.seed(make_venv(name="Data Science"), make_venv(name="web"))

    response = client.get("/venvs", params={"search": "data"})

    assert response.status_code == status_codes.HTTP_200_OK
    body = response.json()
    assert body["count"] == 1
    assert [venv["name"] for venv in body["result"]] == ["Data Science"]


def test_list_counts_what_the_search_matched_rather_than_every_venv(client, venv_repository):
    venv_repository.seed(make_venv(name="a one"), make_venv(name="a two"), make_venv(name="b"))

    response = client.get("/venvs", params={"search": "a ", "limit": 1})

    body = response.json()
    assert body["count"] == 2
    assert len(body["result"]) == 1


def test_list_treats_a_blank_search_as_no_search(client, venv_repository):
    venv_repository.seed(make_venv(name="a"), make_venv(name="b"))

    response = client.get("/venvs", params={"search": "   "})

    assert response.json()["count"] == 2


@pytest.mark.parametrize(
    ("order", "expected"),
    [
        ("default", ["b", "a"]),
        ("name_asc", ["a", "b"]),
        ("name_desc", ["b", "a"]),
    ],
)
def test_list_sorts_the_page(client, venv_repository, order, expected):
    venv_repository.seed(make_venv(id=1, name="b"), make_venv(id=2, name="a"))

    response = client.get("/venvs", params={"order": order})

    assert [venv["name"] for venv in response.json()["result"]] == expected


def test_list_rejects_an_order_it_does_not_know(client, venv_repository):
    response = client.get("/venvs", params={"order": "size"})

    assert response.status_code == status_codes.HTTP_400_BAD_REQUEST


def test_retrieve_returns_the_venv(client, venv_repository):
    stored = venv_repository.seed(
        make_venv(name="data", libs=[make_library(name="pandas")], status=VenvStatus.COMPLETED)
    )[0]

    response = client.get(f"/venvs/{stored.id}")

    assert response.status_code == status_codes.HTTP_200_OK
    body = response.json()
    assert body["id"] == stored.id
    assert body["name"] == "data"
    assert body["status"] == "completed"
    assert [lib["name"] for lib in body["libs"]] == ["pandas"]


GENERIC_FAILURE = "The build failed because of a server error."


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        pytest.param(
            RuntimeError("[Errno 30] Read-only file system: '/var/lib/sandbox/venv-4711'"),
            GENERIC_FAILURE,
            id="unexpected-exception",
        ),
        pytest.param(
            errors.CustomLibraryNameNotFoundError(name="acme-private-lib"),
            "A custom library the virtual environment names isn't stored in the sandbox.",
            id="library-not-stored",
        ),
        pytest.param(
            errors.CustomLibraryNotPublishedError(name="acme-private-lib"),
            "A custom library the virtual environment names has no built version yet.",
            id="library-not-published",
        ),
        pytest.param(
            errors.WheelNotBuiltError(wheel_id=4711, status="failed"),
            "This version has no wheel file: it is still being built, or its build failed.",
            id="id-bearing-domain-error",
        ),
        pytest.param(
            port_errors.PackageVersionNotFoundError(package="pandas", specification=">=99"),
            "Package 'pandas' has no version matching '>=99'.",
            id="uv-failure-keeps-its-text",
        ),
        pytest.param(
            port_errors.EnvironmentBuildError(),
            "The environment couldn't be built.",
            id="uv-generic-build-failure",
        ),
    ],
)
def test_retrieve_tells_why_a_build_failed_without_ids_or_internals(
    client, venv_repository, failure, expected
):
    venv = make_venv(name="data")
    venv.mark_as_failed(failure)
    stored = venv_repository.seed(venv)[0]

    response = client.get(f"/venvs/{stored.id}")

    body = response.json()
    assert (body["status"], body["error"]) == ("failed", expected)
    assert "4711" not in response.text
    assert "acme-private-lib" not in response.text


def test_retrieve_answers_a_failure_code_it_does_not_know_with_the_generic_text(
    client, venv_repository
):
    """A code written by a newer release, or renamed since, still reads as something."""
    stored = venv_repository.seed(
        make_venv(status=VenvStatus.FAILED, error_code="code_from_a_newer_release")
    )[0]

    assert client.get(f"/venvs/{stored.id}").json()["error"] == GENERIC_FAILURE


def test_retrieve_of_a_build_failure_without_its_text_reads_as_the_fixed_text(
    client, venv_repository
):
    """Rows the data migration coded from an earlier release's generic text keep no text."""
    stored = venv_repository.seed(
        make_venv(status=VenvStatus.FAILED, error_code="build_failed")
    )[0]

    assert client.get(f"/venvs/{stored.id}").json()["error"] == (
        "The environment couldn't be built."
    )


def test_retrieve_has_no_error_for_a_venv_that_never_failed(client, venv_repository):
    stored = venv_repository.seed(make_venv(status=VenvStatus.COMPLETED))[0]

    assert client.get(f"/venvs/{stored.id}").json()["error"] is None


def test_create_returns_201_and_stores_the_venv(client, venv_repository):
    response = client.post(
        "/venvs",
        json={"name": "data", "libs": [{"name": "pandas", "specification": ">=2.0"}]},
    )

    assert response.status_code == status_codes.HTTP_201_CREATED
    body = response.json()
    assert body["name"] == "data"
    assert body["status"] == "declared"
    assert venv_repository.rows[body["id"]].name == "data"


def test_update_returns_the_updated_venv(client, venv_repository):
    stored = venv_repository.seed(make_venv(name="old"))[0]

    response = client.patch(f"/venvs/{stored.id}", json={"name": "new"})

    assert response.status_code == status_codes.HTTP_200_OK
    assert response.json()["name"] == "new"
    assert venv_repository.rows[stored.id].name == "new"


def test_update_of_libraries_returns_the_venv_to_declared(client, venv_repository):
    stored = venv_repository.seed(make_venv(status=VenvStatus.COMPLETED))[0]

    response = client.patch(
        f"/venvs/{stored.id}", json={"libs": [{"name": "numpy", "specification": ""}]}
    )

    assert response.status_code == status_codes.HTTP_200_OK
    assert response.json()["status"] == "declared"


def test_create_cannot_mark_a_venv_as_a_system_venv(client, venv_repository):
    client.post("/venvs", json={"name": "default", "libs": [], "system_key": "default"})

    assert all(row.system_key is None for row in venv_repository.rows.values())


def test_update_of_a_system_venv_returns_409(client, venv_repository):
    stored = venv_repository.seed(make_venv(name="default", system_key="default"))[0]

    response = client.patch(f"/venvs/{stored.id}", json={"name": "mine"})

    assert response.status_code == status_codes.HTTP_409_CONFLICT
    assert venv_repository.rows[stored.id].name == "default"


def test_remove_of_a_system_venv_returns_409(client, venv_repository):
    stored = venv_repository.seed(make_venv(name="default", system_key="default"))[0]

    response = client.delete(f"/venvs/{stored.id}")

    assert response.status_code == status_codes.HTTP_409_CONFLICT
    assert stored.id in venv_repository.rows


def test_remove_returns_204_and_deletes_the_venv(client, venv_repository):
    stored = venv_repository.seed(make_venv())[0]

    response = client.delete(f"/venvs/{stored.id}")

    assert response.status_code == status_codes.HTTP_204_NO_CONTENT
    assert stored.id not in venv_repository.rows


def test_create_carries_the_library_description_and_pinned_version(client, venv_repository):
    response = client.post(
        "/venvs",
        json={
            "name": "data",
            "libs": [
                {
                    "name": "Pandas",
                    "description": "dataframes",
                    "specification": ">=2.0",
                    "version": "2.1.0",
                }
            ],
        },
    )

    assert response.status_code == status_codes.HTTP_201_CREATED
    assert response.json()["libs"] == [
        {
            "name": "pandas",
            "description": "dataframes",
            "specification": ">=2.0",
            "version": "2.1.0",
            "available_version": None,
            "is_custom": False,
        }
    ]


def test_create_defaults_the_optional_library_fields(client, venv_repository):
    response = client.post("/venvs", json={"name": "data", "libs": [{"name": "pandas"}]})

    assert response.status_code == status_codes.HTTP_201_CREATED
    assert response.json()["libs"] == [
        {
            "name": "pandas",
            "description": None,
            "specification": "",
            "version": None,
            "available_version": None,
            "is_custom": False,
        }
    ]


def test_create_rejects_a_version_outside_its_specification(client, venv_repository):
    response = client.post(
        "/venvs",
        json={
            "name": "data",
            "libs": [{"name": "pandas", "specification": ">=2.0", "version": "1.9.0"}],
        },
    )

    assert response.status_code == status_codes.HTTP_400_BAD_REQUEST
    assert venv_repository.rows == {}


def test_update_replaces_the_whole_library_list(client, venv_repository):
    stored = venv_repository.seed(make_venv(libs=[make_library(name="pandas")]))[0]

    response = client.patch(
        f"/venvs/{stored.id}",
        json={"libs": [{"name": "numpy", "specification": ">=1.26"}]},
    )

    assert response.status_code == status_codes.HTTP_200_OK
    assert [lib["name"] for lib in response.json()["libs"]] == ["numpy"]
    assert [lib.name for lib in venv_repository.rows[stored.id].libs] == ["numpy"]


def test_update_without_libraries_leaves_them_alone(client, venv_repository):
    stored = venv_repository.seed(make_venv(libs=[make_library(name="pandas")]))[0]

    response = client.patch(f"/venvs/{stored.id}", json={"name": "new"})

    assert response.status_code == status_codes.HTTP_200_OK
    assert [lib["name"] for lib in response.json()["libs"]] == ["pandas"]


def test_retrieve_carries_the_database_timestamps(client, venv_repository):
    moment = datetime(2026, 10, 14, 11, 17, 37, tzinfo=UTC)
    stored = venv_repository.seed(make_venv(created_at=moment, updated_at=moment))[0]

    response = client.get(f"/venvs/{stored.id}")

    body = response.json()
    assert datetime.fromisoformat(body["created_at"]) == moment
    assert datetime.fromisoformat(body["updated_at"]) == moment


def test_a_venv_created_through_the_api_comes_back_stamped(client):
    response = client.post("/venvs", json={"name": "data", "libs": []})

    body = response.json()
    assert datetime.fromisoformat(body["created_at"]).tzinfo is not None
    assert datetime.fromisoformat(body["updated_at"]).tzinfo is not None


def test_update_returns_the_bumped_updated_at_and_keeps_created_at(client, venv_repository):
    stamped = datetime(2026, 10, 14, 11, 17, 37, tzinfo=UTC)
    stored = venv_repository.seed(make_venv(name="old", created_at=stamped, updated_at=stamped))[0]

    body = client.patch(f"/venvs/{stored.id}", json={"name": "new"}).json()

    assert datetime.fromisoformat(body["created_at"]) == stamped
    assert datetime.fromisoformat(body["updated_at"]) > stamped


def test_create_rejects_the_same_library_declared_twice(client, venv_repository):
    response = client.post(
        "/venvs",
        json={
            "name": "data",
            "libs": [
                {"name": "pydantic", "specification": "==2.0"},
                {"name": "pydantic", "specification": "==2.1"},
            ],
        },
    )

    assert response.status_code == status_codes.HTTP_400_BAD_REQUEST
    assert "pydantic" in response.json()["errors"][0]["detail"]
    assert venv_repository.rows == {}


def test_create_stores_and_returns_whether_a_library_is_custom(client, venv_repository):
    response = client.post(
        "/venvs",
        json={
            "name": "data",
            "libs": [
                {"name": "requests", "specification": ">=2.0"},
                {"name": "acme-core", "specification": ">=1", "is_custom": True},
            ],
        },
    )

    assert response.status_code == status_codes.HTTP_201_CREATED
    body = response.json()
    assert [lib["is_custom"] for lib in body["libs"]] == [False, True]
    assert [lib.is_custom for lib in venv_repository.rows[body["id"]].libs] == [False, True]


# One case per kind of refusal: which names and specifications are refused is pinned
# by the domain tables.
def test_create_rejects_a_library_name_uv_would_read_as_more_than_a_package(
    client, venv_repository
):
    response = client.post(
        "/venvs",
        json={"name": "data", "libs": [{"name": "six\n-i http://internal-host:9/simple"}]},
    )

    assert response.status_code == status_codes.HTTP_400_BAD_REQUEST
    assert venv_repository.rows == {}


def test_create_rejects_a_specification_using_arbitrary_equality(client, venv_repository):
    response = client.post(
        "/venvs",
        json={"name": "data", "libs": [{"name": "numpy", "specification": "===/etc"}]},
    )

    assert response.status_code == status_codes.HTTP_400_BAD_REQUEST
    assert "use '=='" in response.text
    assert venv_repository.rows == {}


def test_update_rejects_a_library_name_uv_would_read_as_more_than_a_package(
    client, venv_repository
):
    stored = venv_repository.seed(make_venv(libs=[make_library(name="pandas")]))[0]

    response = client.patch(
        f"/venvs/{stored.id}", json={"libs": [{"name": "six\n-r /etc/passwd"}]}
    )

    assert response.status_code == status_codes.HTTP_400_BAD_REQUEST
    assert [lib.name for lib in venv_repository.rows[stored.id].libs] == ["pandas"]


def test_create_accepts_libraries_declared_with_extras(client, venv_repository):
    response = client.post(
        "/venvs",
        json={
            "name": "data",
            "libs": [
                {"name": "requests[socks]", "specification": ">=2.0"},
                {"name": "httpx[http2,cli]", "specification": ">=0.27, <1"},
            ],
        },
    )

    assert response.status_code == status_codes.HTTP_201_CREATED
    body = response.json()
    assert [(lib["name"], lib["specification"]) for lib in body["libs"]] == [
        ("requests[socks]", ">=2.0"),
        ("httpx[http2,cli]", ">=0.27, <1"),
    ]
    assert [lib.requirement for lib in venv_repository.rows[body["id"]].libs] == [
        "requests[socks]>=2.0",
        "httpx[http2,cli]>=0.27, <1",
    ]


def test_create_refuses_a_version_bound_in_a_library_name(client, venv_repository):
    """Export files of earlier releases carry `numpy>=1` as the name; the refusal says
    where the version goes."""
    response = client.post("/venvs", json={"name": "data", "libs": [{"name": "numpy>=1"}]})

    assert response.status_code == status_codes.HTTP_400_BAD_REQUEST
    assert "put a version in the specification" in response.text
    assert venv_repository.rows == {}


# The name's column holds 255 characters: a longer one is a 400, not a database error.
def test_create_accepts_a_venv_name_as_long_as_its_column(client, venv_repository):
    response = client.post("/venvs", json={"name": "v" * 255, "libs": []})

    assert response.status_code == status_codes.HTTP_201_CREATED
    assert venv_repository.rows[response.json()["id"]].name == "v" * 255


def test_create_refuses_a_venv_name_longer_than_its_column(client, venv_repository):
    response = client.post("/venvs", json={"name": "v" * 256, "libs": []})

    assert response.status_code == status_codes.HTTP_400_BAD_REQUEST
    assert "at most 255 characters" in response.text
    assert venv_repository.rows == {}


def test_update_accepts_a_venv_name_as_long_as_its_column(client, venv_repository):
    stored = venv_repository.seed(make_venv(name="old"))[0]

    response = client.patch(f"/venvs/{stored.id}", json={"name": "v" * 255})

    assert response.status_code == status_codes.HTTP_200_OK
    assert venv_repository.rows[stored.id].name == "v" * 255


def test_update_refuses_a_venv_name_longer_than_its_column(client, venv_repository):
    stored = venv_repository.seed(make_venv(name="old"))[0]

    response = client.patch(f"/venvs/{stored.id}", json={"name": "v" * 256})

    assert response.status_code == status_codes.HTTP_400_BAD_REQUEST
    assert "at most 255 characters" in response.text
    assert venv_repository.rows[stored.id].name == "old"


def test_create_refuses_a_specification_with_an_empty_clause(client, venv_repository):
    response = client.post(
        "/venvs",
        json={"name": "data", "libs": [{"name": "numpy", "specification": ">=1,,<2"}]},
    )

    assert response.status_code == status_codes.HTTP_400_BAD_REQUEST
    assert "has an empty clause" in response.text
    assert venv_repository.rows == {}


def test_create_stores_the_scope(client, venv_repository):
    response = client.post("/venvs", json={"name": "data", "libs": [], "scope": "org-1"})

    assert response.status_code == status_codes.HTTP_201_CREATED
    assert venv_repository.rows[response.json()["id"]].scope == "org-1"


def test_update_moves_the_venv_to_a_scope(client, venv_repository):
    stored = venv_repository.seed(make_venv(name="data"))[0]

    response = client.patch(f"/venvs/{stored.id}", json={"scope": "org-1"})

    assert response.status_code == status_codes.HTTP_200_OK
    assert venv_repository.rows[stored.id].scope == "org-1"


def updatable_pandas():
    return make_library(
        name="pandas", specification=">=2.0", version="2.1.0", available_version="2.2.0"
    )


def test_retrieve_shows_the_available_version(client, venv_repository):
    stored = venv_repository.seed(
        make_venv(name="data", status=VenvStatus.COMPLETED, libs=[updatable_pandas()])
    )[0]

    body = client.get(f"/venvs/{stored.id}").json()

    assert body["libs"][0]["available_version"] == "2.2.0"


def test_an_available_version_sent_by_a_client_is_not_stored(client, venv_repository):
    stored = venv_repository.seed(make_venv(name="data", status=VenvStatus.COMPLETED))[0]

    client.patch(
        f"/venvs/{stored.id}",
        json={
            "libs": [{"name": "pandas", "specification": ">=2.0", "available_version": "9.0.0"}]
        },
    )

    assert venv_repository.rows[stored.id].libs[0].available_version is None
