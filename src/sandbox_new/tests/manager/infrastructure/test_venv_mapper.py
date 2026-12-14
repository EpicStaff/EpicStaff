"""Behavior of the venv row mapper.

The rows are real ``VenvTable`` instances rather than a hand-rolled double, so a column
the mapper reads but the table does not have fails here instead of in production. Every
column is supplied, which is also what ``RETURNING`` gives the repository, so Piccolo
needs no engine to build one. Piccolo can hand back a JSONB column as a list or as a
string depending on its configuration, so both shapes are covered.
"""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from manager.domain.enums import VenvStatus
from manager.infrastructure.database.venvs.mappers import VenvMapper
from manager.infrastructure.database.venvs.tables import VenvTable
from tests.builders import make_library


def make_row(**overrides):
    fields = {
        "id": 1,
        "name": "default",
        "libs": [],
        "hash": "1abc",
        "status": "completed",
        "error_code": None,
        "error": None,
        "system_key": None,
        "created_at": datetime(2026, 10, 14, 11, 17, 37, tzinfo=UTC),
        "updated_at": datetime(2026, 10, 14, 12, 0, 0, tzinfo=UTC),
    }
    fields.update(overrides)
    return VenvTable(**fields)


def test_to_domain_reads_libraries_given_as_a_list():
    venv = VenvMapper.to_domain(
        make_row(libs=[{"name": "pandas", "specification": ">=2.0", "version": None}])
    )

    assert [(lib.name, lib.specification) for lib in venv.libs] == [("pandas", ">=2.0")]
    assert venv.status is VenvStatus.COMPLETED


def test_to_domain_reads_libraries_given_as_a_json_string():
    venv = VenvMapper.to_domain(
        make_row(libs='[{"name": "pandas", "specification": ">=2.0", "version": null}]')
    )

    assert [lib.name for lib in venv.libs] == ["pandas"]


def test_to_domain_treats_a_null_libraries_column_as_empty():
    assert VenvMapper.to_domain(make_row(libs=None)).libs == []


def test_to_domain_carries_the_failure_code_and_text():
    venv = VenvMapper.to_domain(
        make_row(
            status="failed",
            error_code="package_not_found",
            error="Package 'ghost' does not exist.",
        )
    )

    assert (venv.error_code, venv.error) == ("package_not_found", "Package 'ghost' does not exist.")


def test_dump_libs_round_trips_through_to_domain():
    libs = [
        make_library(
            name="pandas", description="dataframes", specification=">=2.0", version="2.1.0"
        )
    ]

    venv = VenvMapper.to_domain(make_row(libs=VenvMapper.dump_libs(libs)))

    assert venv.libs == libs


def test_to_domain_carries_the_database_timestamps():
    venv = VenvMapper.to_domain(make_row())

    assert venv.created_at == datetime(2026, 10, 14, 11, 17, 37, tzinfo=UTC)
    assert venv.updated_at == datetime(2026, 10, 14, 12, 0, 0, tzinfo=UTC)


def test_to_domain_refuses_a_library_the_rules_refuse():
    """The data migration rewrote every stored entry an earlier release accepted, so a
    row that still holds one is a defect: the read fails and names it."""
    with pytest.raises(ValidationError, match="numpy>=1"):
        VenvMapper.to_domain(
            make_row(libs=[{"name": "numpy>=1", "specification": "", "version": None}])
        )


def test_to_domain_reads_the_system_key():
    venv = VenvMapper.to_domain(make_row(system_key="file_extractor"))

    assert venv.system_key == "file_extractor"


def test_to_domain_keeps_a_system_key_the_sandbox_no_longer_pins():
    """A key dropped from the pins must not break reading the row."""
    assert VenvMapper.to_domain(make_row(system_key="retired")).system_key == "retired"


def test_to_domain_reads_no_system_key_as_none():
    assert VenvMapper.to_domain(make_row()).system_key is None


def test_libraries_round_trip_their_available_version():
    libs = [
        make_library(
            name="pandas", specification=">=2.0", version="2.1.0", available_version="2.2.0"
        )
    ]

    venv = VenvMapper.to_domain(make_row(libs=VenvMapper.dump_libs(libs)))

    assert venv.libs[0].available_version == "2.2.0"


def test_to_domain_reads_a_library_stored_before_available_version_as_none():
    venv = VenvMapper.to_domain(
        make_row(libs=[{"name": "pandas", "specification": ">=2.0", "version": "2.1.0"}])
    )

    assert venv.libs[0].available_version is None
