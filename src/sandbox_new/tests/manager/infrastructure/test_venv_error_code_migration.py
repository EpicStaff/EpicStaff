"""The data migration that turns stored failure texts into codes.

Earlier releases stored any exception's own text on a failed venv or wheel, and a GET
handed it to the user: ids, paths and storage errors included. After the migration a
row keeps its text only when it is one of the uv failures or the earlier migration's
refused-libraries sentence, whose words name nothing but the user's own input. A failure
the user caused whose words name ids keeps its own code and no text. Every other row
keeps the generic code and no text. The suite has no database, so the rule is pinned on
the function each row goes through.
"""

import importlib

import pytest

migration = importlib.import_module(
    "manager.infrastructure.database.venvs.migrations.venvs_2026_11_30t12_01_00_000000"
)


@pytest.mark.parametrize(
    ("stored", "expected_code"),
    [
        pytest.param("Package 'ghost-package' does not exist.", "package_not_found", id="no-package"),
        pytest.param(
            "Package 'pandas' has no version matching '>=99'.",
            "package_version_not_found",
            id="no-version",
        ),
        pytest.param(
            "Package 'pandas' requires versions of its dependencies that conflict with the "
            "other requested packages.",
            "dependency_conflict",
            id="conflict",
        ),
        pytest.param("The environment couldn't be built.", "build_failed", id="generic-build"),
        pytest.param("Could not build a wheel from this source.", "build_failed", id="no-detail"),
        pytest.param(
            "Could not build a wheel from this source: ModuleNotFoundError: No module named "
            "'hatchling'; Failed to build `acme @ file:///src`",
            "build_failed",
            id="build-output",
        ),
        pytest.param("This wheel has no source archive to build.", "build_failed", id="no-archive"),
        pytest.param(
            "The build produced 2 wheels, expected exactly one.", "build_failed", id="many-wheels"
        ),
        pytest.param(
            "Removed libraries an earlier release accepted and this one refuses: 'numpy>=1', "
            "'./local-path'. Declare them again as a package name, with the version in the "
            "specification.",
            "build_failed",
            id="earlier-migration-text",
        ),
    ],
)
def test_a_uv_failure_keeps_its_text_under_its_code(stored, expected_code):
    assert migration._code_stored_failure(stored) == (expected_code, stored)


@pytest.mark.parametrize(
    ("stored", "expected_code"),
    [
        pytest.param(
            "Could not build the environment. Check the library names and version "
            "specifications.",
            "build_failed",
            id="earlier-generic-build",
        ),
        pytest.param(
            "CustomLibrary(name='acme') already exists.",
            "custom_library_name_taken",
            id="library-name-taken",
        ),
        pytest.param(
            "Custom library 'acme' is not stored here.",
            "custom_library_name_not_found",
            id="library-not-stored",
        ),
        pytest.param(
            "Custom library 'acme' has no built version yet. Upload a wheel, or a source "
            "archive that builds into one, before a virtual environment can install it.",
            "custom_library_not_published",
            id="library-not-published",
        ),
        pytest.param(
            "CustomLibrary(id=5) is 'acme', but this is a distribution named 'other'.",
            "wheel_name_mismatch",
            id="wheel-name-mismatch",
        ),
        pytest.param(
            "CustomLibrary(id=5) already has version '1.0'. A version is published once; "
            "delete the existing wheel to replace it, which is only possible while no "
            "virtual environment has that version installed.",
            "wheel_version_taken",
            id="wheel-version-taken",
        ),
    ],
)
def test_a_user_caused_failure_keeps_its_code_but_not_its_text(stored, expected_code):
    # These name ids and library names, so the client reads the fixed text for the code.
    assert migration._code_stored_failure(stored) == (expected_code, None)


@pytest.mark.parametrize(
    "stored",
    [
        pytest.param("CustomLibrary(id=5) not found.", id="id-bearing-domain-error"),
        pytest.param("", id="exception-without-a-message"),
        pytest.param(
            "Traceback: Package 'pandas' does not exist.", id="uv-sentence-inside-other-text"
        ),
        pytest.param(
            "Package '/etc/passwd' does not exist.", id="not-a-package-name"
        ),
    ],
)
def test_any_other_text_is_dropped_for_the_generic_code(stored):
    assert migration._code_stored_failure(stored) == ("server_error", None)
