"""What storing an unsaved Flow files list would change for each node of a flow, for one reader."""

from collections.abc import Mapping, Sequence

from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rest_framework.exceptions import ValidationError
from src.shared.models.storage_scope import StorageAction
from tables.models import Graph
from tables.services.machine_file_access.ceiling import MachineFileAccessCeiling
from tables.services.machine_file_access.errors import FLOW_FILES_KEY
from tables.services.machine_file_access.file_access_resolution import (
    ResolvedAccess,
    allowed_actions,
    allowed_at,
    enforced,
    newly_allowed,
    resolve_list,
)
from tables.services.machine_file_access.flow_file_save import FlowFileSave
from tables.services.machine_file_access.flow_files import FlowFilesOfRun
from tables.services.machine_file_access.flow_node_file_access import (
    FlowNodeFileAccess,
    action_codes,
    node_reference,
    ordered_node_references,
)
from tables.services.machine_file_access.stored_rows import StoredSurfaceRowsOfNodes

_PathAction = tuple[str, StorageAction]


class FlowFileAccessPreview:
    """What storing a flow's whole Flow files list would change for each node, as one reader may be told of it.

    The list is read as the flow's save reads it (`FlowFileSave`): the same problems are
    refused, and the rows of files the reader cannot view stay as stored. Per node with
    file access, what it would gain and lose is compared before (the stored rows) and
    after (the list), as its run's credential gives it (`enforced`), on everything: all
    its surfaces, every row and pick. A pick of a row the list drops goes with the row.

    A change is told (`gained`, `lost`) only on a file the reader can view, and only when
    the same comparison made on the surfaces they are shown and the rows they can view
    finds it too, on a row they see. `has_hidden_changes` is set when, for some node, the
    two comparisons disagree on a file the reader can view (each read with inheritance),
    or the true one changes a file they cannot view; nothing is named or counted. A node
    with nothing told is left out.

    Editing time only: nothing is written. A constant number of queries, whatever the
    number of nodes and rows.

    Args:
        resolver: The reader's actions in the flow's organization.
    """

    def __init__(self, graph: Graph, resolver: EntityPermissionResolver):
        self._graph = graph
        self._resolver = resolver

    def build(self, rows_data: Sequence[Mapping]) -> dict:
        """Return `{"nodes": [...], "has_hidden_changes": bool}` (the endpoint's body).

        Args:
            rows_data: The unsaved list, `[{"storage_file": 12, "actions": ["read"]}]`.

        Raises:
            ValidationError: A problem the save would refuse, by the entry's position.
        """
        save = FlowFileSave(self._graph, MachineFileAccessCeiling(self._resolver))
        problems = save.validate(rows_data)
        if problems:
            raise ValidationError(
                {FLOW_FILES_KEY: {str(index): by_field for index, by_field in problems}}
            )
        rows_before, rows_after = save.access_rows(rows_data)
        access = FlowNodeFileAccess(
            self._graph,
            self._resolver,
            FlowFilesOfRun(self._graph.pk),
            StoredSurfaceRowsOfNodes(),
            more_paths={path for path, *_ in rows_after},
        )
        flow_before, flow_after = resolve_list(rows_before), resolve_list(rows_after)
        shown_before = resolve_list(access.shown_rows(rows_before))
        shown_after = resolve_list(access.shown_rows(rows_after))

        nodes = []
        has_hidden_changes = False
        for node in access.nodes:
            told_gained: set[_PathAction] = set()
            told_lost: set[_PathAction] = set()
            for (gained, lost), (shown_gained, shown_lost) in zip(
                _changes(access.machines(node, flow_before), access.machines(node, flow_after)),
                _changes(
                    access.machines(node, shown_before, shown=True),
                    access.machines(node, shown_after, shown=True),
                ),
                strict=True,
            ):
                for change, shown_change, told in (
                    (gained, shown_gained, told_gained),
                    (lost, shown_lost, told_lost),
                ):
                    told |= _told_pairs(access, change, shown_change)
                    has_hidden_changes |= _has_unseen_changes(access, change, shown_change)
            if told_gained or told_lost:
                nodes.append(
                    {
                        **node_reference(node),
                        "gained": _told(access, told_gained),
                        "lost": _told(access, told_lost),
                    }
                )
        return {"nodes": ordered_node_references(nodes), "has_hidden_changes": has_hidden_changes}


def _changes(
    befores: list[ResolvedAccess], afters: list[ResolvedAccess]
) -> list[tuple[ResolvedAccess, ResolvedAccess]]:
    """Per machine of a node, what it newly gets and what it no longer gets: allow there, unset elsewhere."""
    changes = []
    for before, after in zip(befores, afters, strict=True):
        before, after = enforced(before), enforced(after)
        changes.append((newly_allowed(before, after), newly_allowed(after, before)))
    return changes


def _told_pairs(
    access: FlowNodeFileAccess, change: ResolvedAccess, shown_change: ResolvedAccess
) -> set[_PathAction]:
    """The changed `(path, action)` pairs to tell: on a viewable path a row the reader sees names, found by both."""
    return {
        pair
        for pair in _allowed_pairs(change) & _allowed_pairs(shown_change)
        if access.viewable(pair[0])
    }


def _has_unseen_changes(
    access: FlowNodeFileAccess, change: ResolvedAccess, shown_change: ResolvedAccess
) -> bool:
    """Whether the change differs from what the reader's view of it tells.

    On every path either change names: on a path the reader can view, the two must allow
    the same actions, each read with inheritance (`allowed_at`); on any other path, the
    change must allow nothing. So a hidden row that only repeats a change told on a
    folder above it is no hidden change, and a told folder change that hidden access
    takes back is one.
    """
    return any(
        allowed_at(change, path) != allowed_at(shown_change, path)
        if access.viewable(path)
        else bool(allowed_at(change, path))
        for path in change.keys() | shown_change.keys()
    )


def _allowed_pairs(access: ResolvedAccess) -> set[_PathAction]:
    return {(path, action) for path, item in access.items() for action in allowed_actions(item)}


def _told(access: FlowNodeFileAccess, changes: set[_PathAction]) -> list[dict]:
    """The changes, one entry per file or folder, by path."""
    actions_by_path: dict[str, set[StorageAction]] = {}
    for path, action in changes:
        actions_by_path.setdefault(path, set()).add(action)
    return [
        {
            "storage_file": access.file_id(path),
            "reference_names": {"storage_file": path},
            "actions": action_codes(actions),
        }
        for path, actions in sorted(actions_by_path.items())
    ]
