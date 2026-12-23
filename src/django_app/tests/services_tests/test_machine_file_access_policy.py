"""Machine file access rows become exactly the storage policy they resolve to.

Rows are resolved (`resolve_list`, `merge_surfaces`) and turned into a credential's
entries (`to_entries`); the policy builder turns those into statements. All pure: rows
in, policy out. What the policy lets the account do is what is asserted.
"""

import json

import pytest
from storage_credentials.exceptions import CredentialScopeValidationError
from storage_credentials.policies import build_temporary_policy
from tables.services.machine_file_access.file_access_entries import CompiledFileAccess
from tables.services.machine_file_access.errors import MachineFileAccessTooLargeError
from tables.services.machine_file_access.file_access_resolution import (
    merge_surfaces,
    resolve_list,
    to_entries,
)
from tables.services.machine_file_access.size import assert_list_fits

from tests.machine_file_access_test_helpers import policy_allows

ALLOW, DENY, UNSET = "allow", "deny", "unset"
GET, PUT, DELETE, LIST = "s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:ListBucket"
OWN_FOLDER = "sessions/5/"


def _row(path, *, list_=UNSET, view=UNSET, edit=UNSET, delete=UNSET):
    item_type = "folder" if path.endswith("/") else "file"
    return (path, item_type, list_, view, edit, delete)


def _entries(rows) -> CompiledFileAccess:
    return to_entries(resolve_list(rows))


def _policy(access: CompiledFileAccess) -> dict:
    """The policy of a session run of org 1 holding `access`."""
    return build_temporary_policy(
        "bucket", org_prefix="org_1", access=access, own_folders={OWN_FOLDER}
    )


def _can(policy: dict, action: str, key: str) -> bool:
    return policy_allows(policy, action, f"org_1/{key}")


def _listing_prefixes(policy: dict, effect: str) -> list[str]:
    return [
        prefix
        for statement in policy["Statement"]
        if statement["Effect"] == effect and statement["Action"] == [LIST]
        for prefix in statement["Condition"]["StringLike"]["s3:prefix"]
    ]


def _size(policy: dict) -> int:
    return len(json.dumps(policy, separators=(",", ":")).encode())


def _single_files(count: int) -> CompiledFileAccess:
    return _entries(
        _row(f"reports/2026/invoice-{index:04}.pdf", view=ALLOW) for index in range(count)
    )


@pytest.mark.parametrize(
    ("flags", "allowed", "refused"),
    [({"view": ALLOW}, GET, PUT), ({"edit": ALLOW}, PUT, GET)],
    ids=["view-gives-get-only", "edit-without-view-gives-put-only"],
)
def test_each_allowed_flag_gives_its_own_storage_action_only(flags, allowed, refused):
    policy = _policy(_entries([_row("reports/q1.csv", **flags)]))

    assert _can(policy, allowed, "reports/q1.csv")
    assert not _can(policy, refused, "reports/q1.csv")


def test_a_file_row_inside_an_allowed_folder_closes_what_it_does_not_allow():
    policy = _policy(
        _entries(
            [
                _row("reports/", view=ALLOW, edit=ALLOW, delete=ALLOW),
                _row("reports/salaries.csv", view=ALLOW),
            ]
        )
    )

    assert _can(policy, GET, "reports/salaries.csv")
    assert not _can(policy, PUT, "reports/salaries.csv")
    assert not _can(policy, DELETE, "reports/salaries.csv")
    for action in (GET, PUT, DELETE):
        assert _can(policy, action, "reports/q1.csv")


@pytest.mark.parametrize(
    ("subfolder_flags", "subfolder_listable"),
    [({"list_": DENY}, False), ({"list_": ALLOW, "view": DENY}, True)],
    ids=["closed-list", "closed-view"],
)
def test_only_a_closed_list_on_a_folder_stops_listing_it_directly(subfolder_flags, subfolder_listable):
    policy = _policy(
        _entries([_row("reports/", list_=ALLOW, view=ALLOW), _row("reports/hr/", **subfolder_flags)])
    )

    for listed_prefix in ("reports/hr/", "reports/hr", "reports/hr/2026/"):
        assert _can(policy, LIST, listed_prefix) is subfolder_listable
    assert _can(policy, LIST, "reports/")
    assert _can(policy, LIST, "reports/finance/")


def test_closed_rows_in_the_runs_own_folder_or_on_a_sibling_leave_the_own_folder_usable():
    """The own folder is the run's workspace; "sessions/50/" only starts like it."""
    policy = _policy(
        _entries(
            [
                _row("sessions/", list_=ALLOW, view=ALLOW, edit=ALLOW, delete=ALLOW),
                _row("sessions/50/"),
                _row("sessions/5/notes.txt"),
            ]
        )
    )

    for action in (GET, PUT, DELETE):
        assert _can(policy, action, "sessions/5/out.csv")
        assert _can(policy, action, "sessions/5/notes.txt")
        assert not _can(policy, action, "sessions/50/out.csv")
        assert _can(policy, action, "sessions/6/out.csv")
    assert _can(policy, LIST, "sessions/5/")
    assert not _can(policy, LIST, "sessions/50/")


def test_a_folder_row_never_reaches_a_sibling_whose_name_starts_the_same():
    policy = _policy(_entries([_row("fin/", view=ALLOW), _row("finance/x.csv", view=ALLOW)]))

    assert _can(policy, GET, "finance/x.csv")
    assert _can(policy, GET, "fin/x.csv")
    assert not _can(policy, GET, "finance/y.csv")


def test_single_file_has_no_list_bucket_prefix_entry():
    policy = _policy(
        _entries([_row("reports/q1.csv", list_=ALLOW, view=ALLOW), _row("shared/", list_=ALLOW)])
    )

    assert _listing_prefixes(policy, "Allow") == ["org_1/sessions/5/*", "org_1/shared/*"]
    assert _can(policy, GET, "reports/q1.csv")


@pytest.mark.parametrize("path", ["*/", "report?.csv", "${aws:username}/"])
def test_wildcard_or_policy_variable_in_a_path_is_refused(path):
    with pytest.raises(CredentialScopeValidationError) as error:
        assert_list_fits(_entries([_row(path, view=ALLOW)]))

    assert error.value.status_code == 400
    assert f"Rename '{path}'" in str(error.value)


def test_equal_access_has_equal_keys_and_order_does_not_matter():
    first = [_row("reports/", view=ALLOW), _row("reports/q1.csv", delete=DENY)]
    second = [_row("shared/", edit=ALLOW)]

    assert _entries(first).key == _entries(reversed(first)).key
    assert (
        to_entries(merge_surfaces([resolve_list(first), resolve_list(second)])).key
        == to_entries(merge_surfaces([resolve_list(second), resolve_list(first)])).key
    )
    widened = [_row("reports/", view=ALLOW, edit=ALLOW), _row("reports/q1.csv", delete=DENY)]
    assert _entries(widened).key != _entries(first).key


def test_forty_single_files_fit_and_sixty_do_not(settings):
    settings.STORAGE_BUCKET_NAME = "epicstaff"

    assert_list_fits(_single_files(40))
    with pytest.raises(MachineFileAccessTooLargeError) as error:
        assert_list_fits(_single_files(60))

    assert error.value.status_code == 400
    assert str(error.value) == "Too many single files — grant their folder instead"


def test_policy_never_exceeds_the_limit_setting(settings):
    settings.STORAGE_BUCKET_NAME = "bucket"
    settings.STORAGE_TEMPORARY_POLICY_MAX_BYTES = 2000
    fitting_counts = []
    for count in range(1, 30):
        access = _single_files(count)
        try:
            assert_list_fits(access)
        except MachineFileAccessTooLargeError:
            continue
        fitting_counts.append(count)
        assert _size(_policy(access)) <= 2000

    assert fitting_counts and fitting_counts[-1] < 29
