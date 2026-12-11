"""`CredentialScopeValidator` is the last check before a trusted scope
(org_id/storage_org_prefix/storage_allowed_paths) is used to mint a MinIO
temporary service account (a sandboxed process claiming its own org_id/prefix).

Every entry of `storage_allowed_paths` is always namespaced under
`storage_org_prefix` (`f"{prefix}/{path}"`), so a path can only "escape" the
prefix through `..` traversal or an empty entry.
"""

import pytest
from storage_credentials.exceptions import CredentialScopeValidationError
from storage_credentials.services.scope_validator import CredentialScopeValidator


@pytest.fixture
def validator() -> CredentialScopeValidator:
    return CredentialScopeValidator()


@pytest.mark.parametrize(
    ("paths", "scoped_folders"),
    [
        (["flowA", "flowB/subdir"], {"org_1/flowA", "org_1/flowB/subdir"}),
        # Naming another org's prefix only creates a folder inside this org.
        (["org_2/secret"], {"org_1/org_2/secret"}),
    ],
    ids=["subfolders", "another-orgs-name-is-nested"],
)
def test_allowed_paths_are_scoped_under_the_org_prefix(validator, paths, scoped_folders):
    scope = validator.validate(org_id=1, storage_org_prefix="org_1", storage_allowed_paths=paths)

    assert scope.shared == scoped_folders
    assert scope.own == frozenset()


def test_own_paths_are_scoped_and_taken_out_of_the_shared_folders(validator):
    scope = validator.validate(
        org_id=1,
        storage_org_prefix="org_1",
        storage_allowed_paths=["reports/", "sessions/5/"],
        own_paths=["sessions/5/"],
    )

    assert scope.own == {"org_1/sessions/5/"}
    assert scope.shared == {"org_1/reports/"}


@pytest.mark.parametrize("own_path", ["../org_2/", "", ".recycle-bin/x/"])
def test_an_own_path_that_could_reach_outside_the_org_is_rejected(validator, own_path):
    with pytest.raises(CredentialScopeValidationError):
        validator.validate(
            org_id=1,
            storage_org_prefix="org_1",
            storage_allowed_paths=["reports/"],
            own_paths=[own_path],
        )


@pytest.mark.parametrize(
    ("org_id", "prefix", "paths"),
    [
        (1, "org_1", ["../org_2/secret"]),
        (1, "org_1", ["flowA/../../org_2/secret"]),
        # Fail closed: no paths must never default to the whole org prefix.
        (1, "org_1", None),
        (1, "org_1", []),
        (1, "org_1", [""]),
        (0, "org_1", ["flowA"]),
        (1, "", ["flowA"]),
        (1, "org_1", [".recycle-bin"]),
        (1, "org_1", ["/.recycle-bin/batch/report.pdf"]),
    ],
    ids=[
        "traversal",
        "nested-traversal",
        "paths-unset",
        "paths-empty",
        "empty-path",
        "no-org",
        "no-prefix",
        "recycle-bin",
        "inside-recycle-bin",
    ],
)
def test_a_scope_that_could_reach_outside_its_folders_is_rejected(validator, org_id, prefix, paths):
    with pytest.raises(CredentialScopeValidationError):
        validator.validate(org_id=org_id, storage_org_prefix=prefix, storage_allowed_paths=paths)


def test_a_missing_scope_is_refused_without_naming_internals(validator):
    """The detail is rendered verbatim to the API client."""
    with pytest.raises(CredentialScopeValidationError) as exc_info:
        validator.validate(org_id=7, storage_org_prefix="org_7", storage_allowed_paths=[])

    message = str(exc_info.value)
    for internal_reference in ("converter_service", ".py", "session_id", "GraphStorageFile", "org_7"):
        assert internal_reference not in message
