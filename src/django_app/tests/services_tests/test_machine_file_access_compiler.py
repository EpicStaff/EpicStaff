"""Machine file access lists compile into exactly the storage policy their flags say.

The compiler and the policy builder are pure: rows in, entries and policy out.
"""

import json
from fnmatch import fnmatchcase

import pytest
from src.shared.models.storage_scope import StorageAccessEntry, StorageAction
from storage_credentials.exceptions import CredentialScopeValidationError
from storage_credentials.policies import build_temporary_policy
from tables.services.machine_file_access.compiler import (
    CompiledFileAccess,
    MachineFileAccessCompiler,
)
from tables.services.machine_file_access.errors import MachineFileAccessTooLargeError
from tables.services.machine_file_access.size import assert_list_fits

ALLOW, DENY, UNSET = "allow", "deny", "unset"
GET, PUT, DELETE, LIST = "s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:ListBucket"
OWN_FOLDER = "sessions/5/"

compiler = MachineFileAccessCompiler()


def _row(path, *, list_=UNSET, view=UNSET, edit=UNSET, delete=UNSET):
    item_type = "folder" if path.endswith("/") else "file"
    return (path, item_type, list_, view, edit, delete)


def _policy(access: CompiledFileAccess) -> dict:
    """The policy of a session run of org 1 holding `access`."""
    return build_temporary_policy(
        "bucket", org_prefix="org_1", access=access, own_folders={OWN_FOLDER}
    )


def _object_actions(policy: dict, effect: str, path: str) -> set[str]:
    resource = f"arn:aws:s3:::bucket/org_1/{path}"
    return {
        action
        for statement in policy["Statement"]
        if statement["Effect"] == effect and resource in statement["Resource"]
        for action in statement["Action"]
    }


def _listing_prefixes(policy: dict, effect: str) -> list[str]:
    return [
        prefix
        for statement in policy["Statement"]
        if statement["Effect"] == effect and statement["Action"] == [LIST]
        for prefix in statement["Condition"]["StringLike"]["s3:prefix"]
    ]


def _can(policy: dict, action: str, key: str) -> bool:
    """Whether storage lets the account do `action` on `key`: an Allow applies and no Deny does.

    For ListBucket `key` is the listed prefix, matched against the `s3:prefix` conditions.
    """

    def applies(statement: dict) -> bool:
        if action not in statement["Action"]:
            return False
        if action == LIST:
            condition = statement["Condition"]
            return any(
                fnmatchcase(key, pattern) for pattern in condition["StringLike"]["s3:prefix"]
            ) and not any(
                fnmatchcase(key, pattern)
                for pattern in condition.get("StringNotLike", {}).get("s3:prefix", [])
            )
        return any(
            fnmatchcase(f"arn:aws:s3:::bucket/{key}", resource) for resource in statement["Resource"]
        )

    statements = policy["Statement"]
    return any(s["Effect"] == "Allow" and applies(s) for s in statements) and not any(
        s["Effect"] == "Deny" and applies(s) for s in statements
    )


def _size(policy: dict) -> int:
    return len(json.dumps(policy, separators=(",", ":")).encode())


def _single_files(count: int) -> CompiledFileAccess:
    return compiler.compile(
        _row(f"reports/2026/invoice-{index:04}.pdf", view=ALLOW) for index in range(count)
    )


def test_view_row_grants_get_only():
    policy = _policy(compiler.compile([_row("reports/q1.csv", view=ALLOW)]))

    assert _object_actions(policy, "Allow", "reports/q1.csv") == {GET}


def test_edit_without_view_grants_put_only():
    policy = _policy(compiler.compile([_row("reports/q1.csv", edit=ALLOW)]))

    assert _object_actions(policy, "Allow", "reports/q1.csv") == {PUT}


@pytest.mark.parametrize(
    ("denied_flag", "denied_action"),
    [("view", GET), ("edit", PUT), ("delete", DELETE)],
)
def test_deny_row_becomes_an_explicit_deny_statement(denied_flag, denied_action):
    policy = _policy(
        compiler.compile(
            [
                _row("reports/", view=ALLOW, edit=ALLOW, delete=ALLOW),
                _row("reports/salaries.csv", **{denied_flag: DENY}),
            ]
        )
    )

    assert _object_actions(policy, "Deny", "reports/salaries.csv") == {denied_action}
    assert _object_actions(policy, "Allow", "reports/*") == {GET, PUT, DELETE}


@pytest.mark.parametrize("denied_flag", ["list_", "view"])
def test_a_list_or_view_deny_on_a_folder_denies_listing_it_directly(denied_flag):
    policy = _policy(
        compiler.compile(
            [_row("reports/", list_=ALLOW, view=ALLOW), _row("reports/hr/", **{denied_flag: DENY})]
        )
    )

    for listed_prefix in ("org_1/reports/hr/", "org_1/reports/hr", "org_1/reports/hr/2026/"):
        assert not _can(policy, LIST, listed_prefix)
    assert _can(policy, LIST, "org_1/reports/")
    assert _can(policy, LIST, "org_1/reports/finance/")


def test_a_deny_above_the_runs_own_folder_leaves_it_usable_and_still_denies_a_sibling():
    policy = _policy(
        compiler.compile(
            [
                _row("sessions/", list_=DENY, view=DENY, edit=DENY, delete=DENY),
                _row("sessions/6/", list_=ALLOW, view=ALLOW, edit=ALLOW),
                _row("sessions/5/notes.txt", view=DENY),
            ]
        )
    )

    for action in (GET, PUT, DELETE):
        assert _can(policy, action, "org_1/sessions/5/out.csv")
    assert _can(policy, GET, "org_1/sessions/5/notes.txt")
    assert _can(policy, LIST, "org_1/sessions/5/")
    for action in (GET, PUT, DELETE):
        assert not _can(policy, action, "org_1/sessions/6/out.csv")
    assert not _can(policy, LIST, "org_1/sessions/6/")
    assert not _can(policy, LIST, "org_1/sessions/")


@pytest.mark.parametrize("swapped", [False, True])
def test_deny_beats_allow_across_combined_lists(swapped):
    listed_surface = [_row("reports/", view=ALLOW, edit=ALLOW)]
    own_surface = [_row("reports/", edit=DENY), _row("archive/", delete=ALLOW)]
    row_sets = [own_surface, listed_surface] if swapped else [listed_surface, own_surface]

    access = compiler.compile_combined(row_sets)

    assert access.entries == (
        StorageAccessEntry(
            path="archive/", allowed_actions={StorageAction.DELETE}, denied_actions=set()
        ),
        StorageAccessEntry(
            path="reports/",
            allowed_actions={StorageAction.READ},
            denied_actions={StorageAction.WRITE},
        ),
    )


@pytest.mark.parametrize("folder_effect", [ALLOW, DENY])
def test_a_folder_row_never_reaches_a_sibling_whose_name_starts_the_same(folder_effect):
    policy = _policy(
        compiler.compile([_row("fin/", view=folder_effect), _row("finance/x.csv", view=ALLOW)])
    )

    assert _can(policy, GET, "org_1/finance/x.csv")
    assert _can(policy, GET, "org_1/fin/x.csv") is (folder_effect == ALLOW)


def test_a_deny_on_a_sibling_of_the_runs_own_folder_leaves_the_own_folder_usable():
    policy = _policy(
        compiler.compile([_row("sessions/50/", list_=DENY, view=DENY, edit=DENY, delete=DENY)])
    )

    for action in (GET, PUT, DELETE):
        assert _can(policy, action, "org_1/sessions/5/out.csv")
        assert not _can(policy, action, "org_1/sessions/50/out.csv")
    assert _can(policy, LIST, "org_1/sessions/5/")
    assert not _can(policy, LIST, "org_1/sessions/50/")


def test_single_file_has_no_list_bucket_prefix_entry():
    policy = _policy(
        compiler.compile(
            [_row("reports/q1.csv", list_=ALLOW, view=ALLOW), _row("shared/", view=ALLOW)]
        )
    )

    assert _listing_prefixes(policy, "Allow") == ["org_1/sessions/5/*", "org_1/shared/*"]
    assert _object_actions(policy, "Allow", "reports/q1.csv") == {GET}


def test_file_row_covered_by_its_folder_row_is_dropped():
    access = compiler.compile(
        [
            _row("reports/", view=ALLOW, edit=ALLOW, delete=DENY),
            _row("reports/2026/q1.csv", view=ALLOW, delete=DENY),
            _row("reports/q2.csv", view=ALLOW, delete=ALLOW),
            _row("reports/q3.csv", view=ALLOW, edit=DENY),
            _row("archive/q1.csv", view=ALLOW),
            _row("reports/q4.csv"),
        ]
    )

    assert [entry.path for entry in access.entries] == [
        "archive/q1.csv",
        "reports/",
        "reports/q2.csv",
        "reports/q3.csv",
    ]


@pytest.mark.parametrize("path", ["*/", "report?.csv", "${aws:username}/"])
def test_wildcard_or_policy_variable_in_a_path_is_refused(path):
    with pytest.raises(CredentialScopeValidationError) as error:
        assert_list_fits(compiler.compile([_row(path, view=ALLOW)]))

    assert error.value.status_code == 400
    assert f"Rename '{path}'" in str(error.value)


def test_equal_lists_have_equal_keys_and_order_does_not_matter():
    first = [_row("reports/", view=ALLOW), _row("archive/q1.csv", delete=DENY)]
    second = [_row("shared/", edit=ALLOW)]

    assert compiler.compile(first).key == compiler.compile(reversed(first)).key
    assert (
        compiler.compile_combined([first, second]).key
        == compiler.compile_combined([second, first]).key
    )
    widened = [_row("reports/", view=ALLOW, edit=ALLOW), _row("archive/q1.csv", delete=DENY)]
    assert compiler.compile(widened).key != compiler.compile(first).key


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
