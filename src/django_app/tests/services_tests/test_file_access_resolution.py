"""Machine file access resolves by the nearest row, and "unset" never gives an action.

Inside one list an item's own row decides, else the nearest folder row above it. Several
surfaces merge per item and action: any deny closes, else any allow gives, else nothing.
In a flow the agent gets only what its surfaces and the flow's Flow files both allow; a
code node gets the flow's result under the rows it picks. The entries a credential gets
close a path only where an allowed entry above would reach it.

The resolver is pure: rows in, resolved items and entries out.
"""

import pytest
from src.shared.models.storage_scope import StorageAccessEntry, StorageAction
from tables.services.machine_file_access.file_access_resolution import (
    intersect,
    merge_surfaces,
    narrow_to_picks,
    resolve_list,
    to_entries,
)

ALLOW, DENY, UNSET = "allow", "deny", "unset"
LIST, VIEW, EDIT, DELETE = (
    StorageAction.LIST,
    StorageAction.READ,
    StorageAction.WRITE,
    StorageAction.DELETE,
)


def _row(path, *, list_=UNSET, view=UNSET, edit=UNSET, delete=UNSET):
    item_type = "folder" if path.endswith("/") else "file"
    return (path, item_type, list_, view, edit, delete)


def _all(path, value):
    return _row(path, list_=value, view=value, edit=value, delete=value)


def _entry(path, *, allowed=(), denied=()):
    return StorageAccessEntry(
        path=path, allowed_actions=frozenset(allowed), denied_actions=frozenset(denied)
    )


def _allows(entries, action, path):
    """Whether the entries let code do `action` on `path`, as `StorageAccessEntry` reads them.

    An entry on the path or on a folder above it allows the action, and none of them denies it.
    """
    covering = [
        entry
        for entry in entries
        if entry.path == path or (entry.path.endswith("/") and path.startswith(entry.path))
    ]
    return any(action in entry.allowed_actions for entry in covering) and not any(
        action in entry.denied_actions for entry in covering
    )


@pytest.mark.parametrize("closing", [UNSET, DENY])
def test_an_unset_row_closes_exactly_as_a_deny_row(closing):
    surface = [
        _row("general_folder/", list_=closing, view=closing, edit=DENY, delete=DENY),
        _all("general_folder/final_DB_structure1.md", closing),
        _all("general_folder/theory.txt", ALLOW),
    ]

    access = to_entries(resolve_list(surface))

    assert access.entries == (_entry("general_folder/theory.txt", allowed={VIEW, EDIT, DELETE}),)


def test_a_flow_file_row_with_nothing_ticked_closes_the_file_inside_a_ticked_flow_folder():
    surfaces = merge_surfaces([resolve_list([_all("general_folder/", ALLOW)])])
    flow = resolve_list(
        [
            _row("general_folder/", list_=ALLOW, view=ALLOW),
            _all("general_folder/final_DB_structure1.md", UNSET),
            _all("general_folder/theory.txt", UNSET),
        ]
    )

    access = to_entries(intersect(surfaces, flow))

    assert access.entries == (
        _entry("general_folder/", allowed={LIST, VIEW}),
        _entry("general_folder/final_DB_structure1.md", denied={VIEW}),
        _entry("general_folder/theory.txt", denied={VIEW}),
    )


@pytest.mark.parametrize(
    ("other_surface_view", "expected"),
    [
        pytest.param(UNSET, (_entry("general_folder/", allowed={VIEW}),), id="unset-gives-nothing"),
        pytest.param(
            DENY,
            (
                _entry("general_folder/", allowed={VIEW}),
                _entry("general_folder/theory.txt", denied={VIEW}),
            ),
            id="deny-closes",
        ),
    ],
)
def test_only_a_deny_of_another_surface_blocks_what_a_surface_gives(other_surface_view, expected):
    giving_surface = resolve_list([_row("general_folder/", view=ALLOW)])
    other_surface = resolve_list([_row("general_folder/theory.txt", view=other_surface_view)])

    access = to_entries(merge_surfaces([giving_surface, other_surface]))

    assert access.entries == expected


def test_inside_one_list_the_nearest_row_decides_so_a_file_allow_beats_its_folder_deny():
    resolved = resolve_list(
        [_row("reports/", view=DENY), _row("reports/q1.csv", view=ALLOW)],
        at_paths=[("reports/q2.csv", "file")],
    )

    assert resolved["reports/q1.csv"].values[VIEW] == ALLOW
    assert resolved["reports/q1.csv"].own_row is True
    assert resolved["reports/q2.csv"].values[VIEW] == DENY
    assert resolved["reports/q2.csv"].own_row is False


def test_a_file_allowed_inside_a_closed_folder_inside_an_open_folder_stays_closed():
    access = to_entries(
        resolve_list(
            [
                _row("reports/", view=ALLOW),
                _all("reports/hr/", UNSET),
                _row("reports/hr/pay.csv", view=ALLOW),
            ]
        )
    )

    assert _entry("reports/hr/", denied={VIEW}) in access.entries
    assert not _allows(access.entries, VIEW, "reports/hr/pay.csv")
    assert _allows(access.entries, VIEW, "reports/q1.csv")


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        pytest.param(
            _row("reports/", view=ALLOW),
            (_entry("reports/", allowed={VIEW}),),
            id="view-on-a-folder-gives-no-listing",
        ),
        pytest.param(_row("reports/q1.csv", list_=ALLOW), (), id="list-on-a-file-gives-nothing"),
    ],
)
def test_view_does_not_list_and_list_reaches_only_folders(row, expected):
    assert to_entries(resolve_list([row])).entries == expected


def test_a_path_is_closed_once_only_where_an_allow_above_would_reach_it():
    access = to_entries(
        resolve_list(
            [
                _row("reports/", view=ALLOW, edit=ALLOW),
                _all("reports/pay.csv", UNSET),
                _all("reports/hr/", UNSET),
                _all("reports/hr/2026/", UNSET),
                _all("reports/hr/old.csv", DENY),
            ]
        )
    )

    assert access.entries == (
        _entry("reports/", allowed={VIEW, EDIT}),
        _entry("reports/hr/", denied={VIEW, EDIT}),
        _entry("reports/pay.csv", denied={VIEW, EDIT}),
    )


def test_an_agent_in_a_flow_gets_only_what_its_surfaces_and_the_flow_both_allow():
    surfaces = merge_surfaces(
        [
            resolve_list(
                [
                    _row("reports/", view=ALLOW, edit=ALLOW),
                    _row("reports/final/", edit=DENY),
                    _row("archive/", view=ALLOW),
                ]
            )
        ]
    )
    flow = resolve_list(
        [
            _row("reports/", view=ALLOW, edit=ALLOW),
            _row("reports/q1.csv", view=ALLOW),
            # Its name starts with the surface folder's, yet that folder does not reach it.
            _row("reports2/", view=ALLOW),
        ]
    )

    access = to_entries(intersect(surfaces, flow))

    assert access.entries == (
        _entry("reports/", allowed={VIEW, EDIT}),
        _entry("reports/final/", denied={VIEW, EDIT}),
        _entry("reports/q1.csv", denied={EDIT}),
    )


@pytest.mark.parametrize(
    ("view_only", "expected"),
    [
        pytest.param(
            False,
            (
                _entry("general_folder/", allowed={LIST, VIEW, EDIT}),
                _entry("general_folder/theory.txt", denied={VIEW, EDIT}),
            ),
            id="full-slot",
        ),
        pytest.param(
            True,
            (
                _entry("general_folder/", allowed={VIEW}),
                _entry("general_folder/theory.txt", denied={VIEW}),
            ),
            id="view-only-slot",
        ),
    ],
)
def test_a_code_node_gets_the_flow_result_under_its_picks_and_a_flow_closed_file_stays_closed(
    view_only, expected
):
    flow = resolve_list(
        [
            _row("general_folder/", list_=ALLOW, view=ALLOW, edit=ALLOW),
            _all("general_folder/theory.txt", UNSET),
            _row("other/", view=ALLOW),
        ]
    )

    access = to_entries(narrow_to_picks(flow, ["general_folder/"], view_only=view_only))

    assert access.entries == expected
