"""The file access rows surfaces give agents: a surface's own rows and the surfaces of a node.

Outside a flow, attaching a surface counts as adding its rows (spec 8.2), so a copy or an
import attaching one is judged here. In a flow, a node save is judged on what the node
gets there: its surfaces capped by the flow's Flow files (`effective_rows`).
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace

from agents.models.agent_models import AgentDefaultSurface
from agents.models.surface_models import StorageAccess, SurfaceStorageItem
from django.db.models import Model
from tables.services.machine_file_access.ceiling import MachineFileAccessCeiling, reached_in
from tables.services.machine_file_access.compiler import FileAccessRow
from tables.services.machine_file_access.default_surfaces import (
    _assert_new_owner_may_get,
    _assert_old_owner_may_lose,
)
from tables.services.machine_file_access.errors import MachineFileAccessDeniedError
from tables.services.machine_file_access.flow_cap import effective_rows
from tables.services.machine_file_access.rows import (
    _INLINE_SURFACE_ROWS,
    _assert_fits,
    _rows_in,
    _rows_of,
    _rows_of_data,
    _storage_tools_by_surface,
    _storage_tools_of_data,
    _surface_rows,
    shown_row_sets,
)
from tables.services.machine_file_access.stored_rows import _StoredNodeRows
from tables.services.machine_file_access.tool_lock import _rows_of_machines_using_surface


def _assert_node_surfaces_may_be_set(
    ceiling: MachineFileAccessCeiling,
    model: type[Model],
    node: Model | None,
    validated_data: dict,
    stored_rows: _StoredNodeRows,
) -> None:
    """Check a task or agent node's save against what the node gets in its flow after it.

    When the save changes the surfaces the node lists, the rows of its local surface or
    the tools using storage its local surface allows, the saver must hold every action
    the node gets in its flow once saved (`effective_rows`: its surfaces capped by the
    flow's Flow files), judged as one whole: what the node already had needs the saver
    as much as what the save adds. A surface that gives nothing in this flow needs
    nothing. A storage tool runs with exactly that access, so allowing one is judged the
    same way. A save that changes none of the three is not judged here; one that does
    must leave a local surface that fits one credential. The check itself is the one a
    version restore runs (`_assert_node_surfaces_may_change`).

    Call it before anything of the node is written, under the flow's save lock and after
    the save has stored the Flow files it carries: the flow's rows are read from
    `stored_rows` as they will be. The flow is the one the node is in once saved.

    Raises:
        MachineFileAccessTooLargeError: The node's local surface does not fit one credential.
        NodeSurfacesDeniedError: The saver lacks an action the node gets in its flow.
    """
    if "surface_list" not in validated_data and "inline_surface" not in validated_data:
        return
    stored = (
        NodeSurfaces()
        if node is None
        else NodeSurfaces(
            surface_ids=frozenset(stored_rows.surface_ids(model, node)),
            own_rows=tuple(stored_rows.inline_rows(model, node)),
            storage_tools=frozenset(stored_rows.inline_storage_tools(model, node)),
        )
    )
    saved = stored
    if "surface_list" in validated_data:
        saved = replace(
            saved, surface_ids=frozenset(surface.pk for surface in validated_data["surface_list"])
        )
    if "inline_surface" in validated_data:
        inline_data = validated_data["inline_surface"] or {}
        saved = replace(
            saved,
            own_rows=tuple(_rows_of_data(inline_data.get("storage_items", []))),
            storage_tools=frozenset(_storage_tools_of_data(inline_data.get("python_tools", []))),
        )
    _assert_node_surfaces_may_change(
        ceiling,
        before=stored,
        after=saved,
        rows_by_surface=stored_rows.rows_by_surface,
        flow_rows=lambda: stored_rows.flow_rows(
            validated_data["graph"].pk if "graph" in validated_data else node.graph_id
        ),
    )


@dataclass(frozen=True)
class NodeSurfaces:
    """What a task or agent node combines: the surfaces it lists, its own surface's rows, the storage tools that surface allows."""

    surface_ids: frozenset[int] = frozenset()
    own_rows: tuple[FileAccessRow, ...] = ()
    storage_tools: frozenset[int] = frozenset()

    def same_as(self, other: "NodeSurfaces") -> bool:
        """Whether both give the same: the order of the own rows does not matter."""
        return (self.surface_ids, set(self.own_rows), self.storage_tools) == (
            other.surface_ids,
            set(other.own_rows),
            other.storage_tools,
        )


def _assert_node_surfaces_may_change(
    ceiling: MachineFileAccessCeiling,
    *,
    before: NodeSurfaces,
    after: NodeSurfaces,
    rows_by_surface: Callable[[Iterable[int]], Mapping[int, Sequence[FileAccessRow]]],
    flow_rows: Callable[[], list[FileAccessRow]],
) -> None:
    """Check a change of a task or agent node's surfaces, by a save or a version restore.

    A change that gives the same needs nothing. Otherwise the node's own rows must fit
    one credential, and the saver must hold every action the node gets in its flow after
    the change (`effective_rows`), judged as one whole. The rows of the surfaces and of
    the flow are read only for a change. A refusal tells only what the surfaces the saver
    is shown give the node (`shown_row_sets`); the rest only as existing.

    Args:
        rows_by_surface: Reads the rows of each of these surfaces, by surface id.
        flow_rows: Reads the rows of the flow's Flow files as they are after the change.

    Raises:
        MachineFileAccessTooLargeError: The node's own rows do not fit one credential.
        NodeSurfacesDeniedError: The saver lacks an action the node gets in its flow.
    """
    if after.same_as(before):
        return
    _assert_fits(list(after.own_rows))
    surface_rows = rows_by_surface(after.surface_ids)
    flow = flow_rows()
    rows = effective_rows(
        [
            *(surface_rows.get(surface_id, ()) for surface_id in after.surface_ids),
            list(after.own_rows),
        ],
        flow,
    )

    def told_rows() -> list[FileAccessRow]:
        # What the surfaces the saver is shown give the node: a version restore may bring
        # back a surface they are not shown, and its content is never told.
        shown = shown_row_sets(
            ceiling.shown_surfaces(),
            {None: (after.surface_ids, list(after.own_rows))},
            lambda surface_id: surface_rows.get(surface_id, ()),
        )
        return reached_in(effective_rows(shown.get(None, []), flow), rows)

    ceiling.assert_may_give_through_surfaces(rows, told_rows=told_rows)


def _assert_surface_rows_may_be_set(
    ceiling: MachineFileAccessCeiling, surface: Model | None, validated_data: dict
) -> None:
    """Check a surface save against the rows it gives: each agent using it gets them.

    Its own rows, when the save carries them, must fit one credential and need the
    saver's actions for what they newly make reachable. The surface is one list among
    others its agents combine, so a deny it gives up needs the action it denied, even
    when the allow it held back comes from another surface. A tool using storage that
    the save newly allows on a stored surface runs with every row of each machine using
    it (`_rows_of_machines_using_surface`): that needs every action they allow, as
    changing code under the rows does. One refusal for all of it. Handing a stored surface to
    another owner agent, or to none, takes its rows, denies included, from the old
    owner's realtime chat (`_assert_old_owner_may_lose`); giving a surface an owner agent,
    a new surface included, gives the owner's chat its rows and tools as saved
    (`_assert_new_owner_may_get`). Runs before anything is written.

    Raises:
        MachineFileAccessTooLargeError: The rows do not fit one credential.
        MachineFileAccessDeniedError: The saver lacks an action the save makes reachable.
    """
    stored = [] if surface is None else _rows_of(SurfaceStorageItem.objects.filter(surface=surface))
    rows = stored
    changes = []
    if "storage_items" in validated_data:
        rows = _rows_of_data(validated_data["storage_items"])
        _assert_fits(rows)
        changes.append((stored, rows))
    tools = None
    if "python_tools" in validated_data:
        tools = _storage_tools_of_data(validated_data["python_tools"])
        # The machines a stored surface reaches; a new one reaches only its owner's chat,
        # judged with the owner below.
        if surface is not None and tools - _stored_storage_tools(surface):
            changes.extend(
                ((), machine_rows)
                for machine_rows in _rows_of_machines_using_surface(surface, rows)
            )
    refusal = ceiling._refusal_of_each(changes, meets_unseen_allows=True)
    if refusal is not None:
        raise refusal
    if "owner_agent" not in validated_data:
        return
    new_owner = validated_data["owner_agent"]
    old_owner_id = None if surface is None else surface.owner_agent_id
    if (None if new_owner is None else new_owner.pk) == old_owner_id:
        return
    if old_owner_id is not None:
        _assert_old_owner_may_lose(ceiling, surface.owner_agent, surface.pk)
    if new_owner is not None:
        _assert_new_owner_may_get(
            ceiling,
            new_owner,
            None if surface is None else surface.pk,
            rows,
            _stored_storage_tools(surface) if tools is None else tools,
        )


def _stored_storage_tools(surface: Model | None) -> set[int]:
    """The tools using storage a surface allows as stored; none for a surface not stored yet."""
    if surface is None:
        return set()
    return _storage_tools_by_surface([surface.pk]).get(surface.pk, set())


def _assert_surfaces_may_be_binned(
    ceiling: MachineFileAccessCeiling, surfaces: Iterable[Model], *, with_agent: Model | None = None
) -> None:
    """Check binning surfaces: while something uses one, the denies it takes away free what they denied.

    Used means a task or agent node lists it (binned nodes counted: binning the surface
    keeps their link, and restoring their flow brings them back still listing it), an
    agent has it as a default surface, or it has an owner agent. What goes into
    the bin with them (`with_agent`, binned with its owned surfaces) is not counted as
    a user. Their allows go with them and need nothing. One refusal for all of them.

    Raises:
        MachineFileAccessDeniedError: The saver lacks an action a deny of a used surface holds back.
    """
    owners = {surface.pk: surface.owner_agent_id for surface in surfaces}
    rows_by_surface = _surface_rows(owners)
    denying = {
        surface_id
        for surface_id, rows in rows_by_surface.items()
        if any(StorageAccess.DENY in values for _, _, *values in rows)
    }
    if not denying:
        return
    binned_agent_id = None if with_agent is None else with_agent.pk
    used = {
        surface_id for surface_id in denying if owners[surface_id] not in (None, binned_agent_id)
    }
    used |= set(
        AgentDefaultSurface.objects.filter(surface_id__in=denying)
        .exclude(agent_definition_id=binned_agent_id)
        .values_list("surface_id", flat=True)
    )
    for model in _INLINE_SURFACE_ROWS:
        used |= (
            set(
                model._base_manager.filter(surface_list__in=denying).values_list(
                    "surface_list", flat=True
                )
            )
            & denying
        )
    refusal = ceiling._refusal_of_each(
        [(rows_by_surface[surface_id], []) for surface_id in used], meets_unseen_allows=True
    )
    if refusal is not None:
        raise refusal


def _surfaces_refused_anew(
    ceiling: MachineFileAccessCeiling, surface_ids: Iterable[int]
) -> set[int]:
    """The surfaces among `surface_ids` whose rows the saver may not attach anywhere anew.

    Attaching a surface anew counts as adding every row it has. One query for the rows,
    then the ceiling's queries once for every surface (`keys_refused`).
    """
    return ceiling.keys_refused(_surface_rows(surface_ids))


def _refusal_of_attaching(
    ceiling: MachineFileAccessCeiling, surface_ids: Iterable[int]
) -> MachineFileAccessDeniedError | None:
    """The ceiling's refusal of the surfaces' rows judged together: a file reached twice counts once.

    The wording of what `_surfaces_refused_anew` found, judged by the same ceiling.
    """
    rows_by_surface = _surface_rows(surface_ids)
    return ceiling.refusal(before=(), after=_rows_in(rows_by_surface, rows_by_surface))
