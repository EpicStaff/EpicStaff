"""The version a library could be updated to, and when a library keeps it."""

import pytest

from tests.builders import make_library


def test_keeps_a_newer_version_inside_the_specification():
    library = make_library(specification=">=2.0", version="2.1.0", available_version="2.2.0")
    assert library.available_version == "2.2.0"


def test_drops_a_version_outside_the_specification():
    library = make_library(
        specification=">=2.0,<2.2", version="2.1.0", available_version="2.2.0"
    )
    assert library.available_version is None


@pytest.mark.parametrize("available_version", ["2.1.0", "2.0.5"])
def test_drops_a_version_not_newer_than_the_installed_one(available_version):
    library = make_library(
        specification=">=2.0", version="2.1.0", available_version=available_version
    )
    assert library.available_version is None


def test_a_release_is_newer_than_its_prerelease():
    library = make_library(specification=">=2.0", version="2.1.0rc1", available_version="2.1.0")
    assert library.available_version == "2.1.0"


def test_keeps_the_version_of_a_library_not_built_yet():
    library = make_library(specification=">=2.0", available_version="2.2.0")
    assert library.available_version == "2.2.0"


def test_an_exactly_pinned_library_never_carries_one():
    library = make_library(specification="==2.1.0", version="2.1.0", available_version="2.2.0")
    assert library.available_version is None


@pytest.mark.parametrize(
    ("specification", "is_exactly_pinned"),
    [("==2.1.0", True), ("==2.1.*", False), (">=2.0", False), ("==2.1.0,!=2.0", False), ("", False)],
)
def test_is_exactly_pinned_only_for_a_single_exact_version(specification, is_exactly_pinned):
    assert make_library(specification=specification).is_exactly_pinned is is_exactly_pinned


def test_a_build_installing_the_available_version_drops_it():
    library = make_library(specification=">=2.0", version="2.1.0", available_version="2.2.0")
    assert library.with_resolved_version("2.2.0").available_version is None


def test_a_build_installing_an_older_version_keeps_it():
    library = make_library(specification=">=2.0", available_version="2.2.0")
    assert library.with_resolved_version("2.1.0").available_version == "2.2.0"


def test_a_stored_entry_without_the_key_reads_as_none():
    assert make_library(specification=">=2.0", version="2.1.0").available_version is None


def test_unpinned_requirement_ignores_the_installed_version():
    library = make_library(name="pandas", specification=">=2.0", version="2.1.0")
    assert library.unpinned_requirement == "pandas>=2.0"


def test_unpinned_requirement_keeps_extras():
    library = make_library(name="requests[socks]", specification=">=2.0", version="2.31.0")
    assert library.unpinned_requirement == "requests[socks]>=2.0"
