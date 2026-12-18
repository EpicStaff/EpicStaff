"""An agent's file access is its surfaces' access capped by its flow's Flow files.

Per file and action: `(general surfaces ∪ local surface, deny wins) ∩ Flow files`. The cap
only narrows: a surface's denies stay in force, and nothing is allowed that no flow row
gives. The function is pure: compiled surface entries and flow rows in, entries out.
"""

import pytest
from src.shared.models.storage_scope import StorageAction

from rbac.models.enums import Permission
from tables.services.machine_file_access.compiler import MachineFileAccessCompiler
from tables.services.machine_file_access.flow_cap import capped_by_flow_files
from tables.services.machine_file_access.flow_files import flow_file_access_row

ALLOW, DENY, UNSET = "allow", "deny", "unset"
LIST, VIEW, EDIT, DELETE = (
    StorageAction.LIST,
    StorageAction.READ,
    StorageAction.WRITE,
    StorageAction.DELETE,
)

# A flow row's actions as the bits it stores.
_BIT_OF_ACTION = {
    LIST: Permission.LIST,
    VIEW: Permission.READ,
    EDIT: Permission.UPDATE,
    DELETE: Permission.DELETE,
}


def _surface_row(path, *, view=UNSET, edit=UNSET, delete=UNSET):
    item_type = "folder" if path.endswith("/") else "file"
    return (path, item_type, UNSET, view, edit, delete)


def _surfaces(*rows):
    return MachineFileAccessCompiler().compile(rows)


def _flow_row(path, actions):
    item_type = "folder" if path.endswith("/") else "file"
    bitmask = 0
    for action in actions:
        bitmask |= _BIT_OF_ACTION[action]
    return flow_file_access_row(path, item_type, int(bitmask))


def _by_path(access):
    return {
        entry.path: (set(entry.allowed_actions), set(entry.denied_actions))
        for entry in access.entries
    }


def _assert_never_more_than_the_flow(access, flow_rows_with_actions):
    """Each allowed action of the result is given by a flow row on that path or a folder above it."""
    for entry in access.entries:
        given = set()
        for row_path, row_actions in flow_rows_with_actions:
            covers = entry.path == row_path or (
                row_path.endswith("/") and entry.path.startswith(row_path)
            )
            if covers:
                given |= row_actions
        assert set(entry.allowed_actions) <= given, entry.path


EVERY_ACTION = {LIST, VIEW, EDIT, DELETE}


@pytest.mark.parametrize(
    ("surface_rows", "flow_rows", "expected"),
    [
        pytest.param(
            [_surface_row("rep.txt", view=ALLOW, edit=ALLOW, delete=ALLOW)],
            [("rep.txt", {VIEW})],
            {"rep.txt": ({VIEW}, set())},
            id="flow-gives-less-than-the-surfaces",
        ),
        pytest.param(
            [_surface_row("other.txt", view=ALLOW)],
            [("rep.txt", EVERY_ACTION)],
            {},
            id="flow-gives-a-file-no-surface-names",
        ),
        pytest.param(
            [
                _surface_row("finance/", view=ALLOW, edit=ALLOW),
                _surface_row("finance/hr/", view=DENY),
            ],
            [("finance/2026/", {VIEW})],
            {"finance/2026/": ({VIEW}, set()), "finance/hr/": (set(), {VIEW})},
            id="flow-row-inside-a-surface-folder-keeps-the-surface-deny",
        ),
        # A surface denies a path inside a flow row: the deny survives the cap.
        pytest.param(
            [
                _surface_row("reports/", view=ALLOW, edit=ALLOW),
                _surface_row("reports/final/", edit=DENY),
            ],
            [("reports/", {VIEW, EDIT})],
            {"reports/": ({VIEW, EDIT}, set()), "reports/final/": (set(), {EDIT})},
            id="surface-deny-inside-a-flow-row-survives",
        ),
        # A file row whose name starts a folder's path covers nothing in that folder, and
        # each row under a broader surface folder narrows it to that row alone.
        pytest.param(
            [
                _surface_row("finance/", view=ALLOW, edit=ALLOW),
                _surface_row("finance2/", view=ALLOW, edit=ALLOW),
            ],
            [
                ("finance/a.txt", {VIEW, EDIT}),
                ("finance2/", {VIEW}),
                ("finance", EVERY_ACTION),
            ],
            {"finance/a.txt": ({VIEW, EDIT}, set()), "finance2/": ({VIEW}, set())},
            id="a-file-row-never-covers-a-folder-its-name-starts",
        ),
    ],
)
def test_the_agent_gets_its_surfaces_capped_by_the_flow_files(surface_rows, flow_rows, expected):
    access = capped_by_flow_files(
        _surfaces(*surface_rows), [_flow_row(path, actions) for path, actions in flow_rows]
    )

    assert _by_path(access) == expected
    _assert_never_more_than_the_flow(access, flow_rows)
