"""The file access rows surfaces give agents: a surface's own rows and the surfaces of a node.

Outside a flow, attaching a surface counts as adding its rows (spec 8.2), so a copy or an
import attaching one is judged here. In a flow, a node save is judged on what the node
newly gets there: its merged surfaces where the flow's Flow files allow too (`intersect`).
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace

from agents.models.agent_models import AgentDefaultSurface
from agents.models.surface_models import StorageAccess, SurfaceStorageItem
from django.db.models import Model
from tables.services.machine_file_access.ceiling import MachineFileAccessCeiling
from tables.services.machine_file_access.default_surfaces import (
    _assert_new_owner_may_get,
    _assert_old_owner_may_lose,
)
from tables.services.machine_file_access.errors import MachineFileAccessDeniedError
from tables.services.machine_file_access.file_access_entries import FileAccessRow
from tables.services.machine_file_access.file_access_resolution import (
    ResolvedAccess,
    intersect,
    resolve_list,
    resolve_surfaces,
)
from tables.services.machine_file_access.rows import (
    _INLINE_SURFACE_ROWS,
    _assert_fits,
    _detached,
    _rows_in,
    _rows_of,
    _rows_of_data,
    _storage_tools_by_surface,
    _storage_tools_of_data,
    _surface_rows,
    _tools_in,
    shown_row_sets,
)
from tables.services.machine_file_access.stored_rows import _StoredNodeRows
from tables.services.machine_file_access.tool_lock import _row_sets_of_machines_using_surface


def _assert_node_surfaces_may_be_set(
    ceiling: MachineFileAccessCeiling,
    model: type[Model],
    node: Model | None,
    validated_data: dict,
    stored_rows: _StoredNodeRows,
) -> None:
    """Check a task or agent node's save against what the node newly gets in its flow.

    When the save changes the surfaces the node lists, the rows of its local surface or
    the tools using storage its local surface allows, the saver must hold every action
    the node gets in its flow once saved and did not get before (its merged surfaces
    where the flow's Flow files allow too). A surface that gives nothing in this flow
    needs nothing. A storage tool runs with all of that access, so allowing one anew
    needs every action the node gets. A save that changes none of the three is not judged
    here; one that does must leave a local surface that fits one credential. The check
    itself is the one a version restore runs (`_assert_node_surfaces_may_change`).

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
        tools_by_surface=stored_rows.storage_tools_by_surface,
        flow_access=lambda: (
            stored_rows.flow_files(
                validated_data["graph"].pk if "graph" in validated_data else node.graph_id
            ).access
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
    tools_by_surface: Callable[[Iterable[int]], Mapping[int, set[int]]],
    flow_access: Callable[[], ResolvedAccess],
) -> None:
    """Check a change of a task or agent node's surfaces, by a save or a version restore.

    A change that gives the same needs nothing. Otherwise the node's own rows must fit
    one credential, and the saver must hold every action the node gets in its flow after
    the change and did not before (`newly_allowed`). A tool using storage the node
    newly allows, through its own surface or a surface it lists, runs with all of the
    node's access: then every action the node gets after needs the saver. A surface the
    change detaches, and the node's own surface when its rows change, give up their
    denies: each needs the actions it held back, whatever the node's other surfaces and
    its flow allow (`given_up_denies`). The rows of the surfaces and the flow are read
    only for a change. A refusal tells only what the surfaces the saver is shown give
    the node (`shown_row_sets`); the rest only as existing.

    Args:
        rows_by_surface: Reads the rows of each of these surfaces, by surface id.
        tools_by_surface: Reads the tools using storage each of these surfaces allows,
            by surface id.
        flow_access: Reads the flow's Flow files, resolved, as they are after the change.

    Raises:
        MachineFileAccessTooLargeError: The node's own rows do not fit one credential.
        NodeSurfacesDeniedError: The saver lacks an action the node newly gets in its flow.
    """
    if after.same_as(before):
        return
    _assert_fits(resolve_list(after.own_rows))
    surface_ids = before.surface_ids | after.surface_ids
    surface_rows = rows_by_surface(surface_ids)
    tools = tools_by_surface(surface_ids)
    flow = flow_access()

    def in_flow(surfaces: NodeSurfaces) -> ResolvedAccess:
        return intersect(
            resolve_surfaces([*_rows_in(surface_rows, surfaces.surface_ids), surfaces.own_rows]),
            flow,
        )

    def storage_tools(surfaces: NodeSurfaces) -> set[int]:
        return surfaces.storage_tools | _tools_in(tools, surfaces.surface_ids)

    access_after = in_flow(after)
    code_runs_anew = bool(storage_tools(after) - storage_tools(before))
    detached_ids = before.surface_ids - after.surface_ids
    own_list = (resolve_list(before.own_rows), resolve_list(after.own_rows))

    def told() -> tuple[ResolvedAccess, list[tuple[ResolvedAccess, ResolvedAccess]]]:
        # What the surfaces the saver is shown give the node, and the shown surfaces that
        # give up denies: a version restore may bring back, and a save may detach, a
        # surface they are not shown, and its content is never told.
        shown = shown_row_sets(
            ceiling.shown_surfaces(),
            {"after": (after.surface_ids, list(after.own_rows)), "detached": (detached_ids, [])},
            lambda surface_id: surface_rows.get(surface_id, ()),
        )
        return (
            intersect(resolve_surfaces(shown.get("after", [])), access_after),
            # A node's own surface is shown whenever any surface content is (`shown_row_sets`).
            [
                *((resolve_list(rows), {}) for rows in shown.get("detached", [])),
                *([own_list] if shown else []),
            ],
        )

    ceiling.assert_may_give_through_surfaces(
        before={} if code_runs_anew else in_flow(before),
        after=access_after,
        lists_giving_up_denies=[
            *_detached(surface_rows, detached_ids, after.surface_ids),
            own_list,
        ],
        told=told,
    )


def _assert_surface_rows_may_be_set(
    ceiling: MachineFileAccessCeiling, surface: Model | None, validated_data: dict
) -> None:
    """Check a surface save against the rows it gives: each agent using it gets them.

    Its own rows, when the save carries them, must fit one credential and need the
    saver's actions for what they newly allow, resolved before and after. The surface is
    one list among others its agents merge, so a deny it gives up needs the action it
    denied, even when the allow it held back comes from another surface. A tool using
    storage that the save newly allows on a stored surface runs with all that each
    machine using it gets (`_row_sets_of_machines_using_surface`): that needs every
    action they allow, as changing code under them does. One refusal for all of it.
    Handing a stored surface to another owner agent, or to none, takes its rows, denies
    included, from the old owner's realtime chat (`_assert_old_owner_may_lose`); giving a
    surface an owner agent, a new surface included, gives the owner's chat its rows and
    tools as saved (`_assert_new_owner_may_get`). Runs before anything is written.

    Raises:
        MachineFileAccessTooLargeError: The rows do not fit one credential.
        MachineFileAccessDeniedError: The saver lacks an action the save makes reachable.
    """
    stored = [] if surface is None else _rows_of(SurfaceStorageItem.objects.filter(surface=surface))
    rows = stored
    changes = []
    lists_giving_up_denies = []
    if "storage_items" in validated_data:
        rows = _rows_of_data(validated_data["storage_items"])
        list_change = (resolve_list(stored), resolve_list(rows))
        _assert_fits(list_change[1])
        changes.append(list_change)
        lists_giving_up_denies.append(list_change)
    tools = None
    if "python_tools" in validated_data:
        tools = _storage_tools_of_data(validated_data["python_tools"])
        # The machines a stored surface reaches; a new one reaches only its owner's chat,
        # judged with the owner below.
        if surface is not None and tools - _stored_storage_tools(surface):
            changes.extend(
                ({}, resolve_surfaces(row_sets))
                for row_sets in _row_sets_of_machines_using_surface(surface, rows)
            )
    refusal = ceiling._refusal_of_each(changes, lists_giving_up_denies=lists_giving_up_denies)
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
    """Check binning surfaces: while something uses one, the denies it gives up free what they held back.

    Used means a task or agent node lists it (binned nodes counted: binning the surface
    keeps their link, and restoring their flow brings them back still listing it), an
    agent has it as a default surface, or it has an owner agent. What goes into
    the bin with them (`with_agent`, binned with its owned surfaces) is not counted as
    a user. Their allows go with them and need nothing; each deny, resolved within its
    surface, needs the actions it held back, whatever other surfaces allow. One refusal
    for all of them.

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
        [],
        lists_giving_up_denies=[
            (resolve_list(rows_by_surface[surface_id]), {}) for surface_id in used
        ],
    )
    if refusal is not None:
        raise refusal


def _surfaces_refused_anew(
    ceiling: MachineFileAccessCeiling, surface_ids: Iterable[int]
) -> set[int]:
    """The surfaces among `surface_ids` whose rows the saver may not attach anywhere anew.

    Attaching a surface anew counts as adding all it allows. One query for the rows,
    then the ceiling's queries once for every surface (`keys_refused`).
    """
    return ceiling.keys_refused(
        {
            surface_id: [resolve_list(rows)]
            for surface_id, rows in _surface_rows(surface_ids).items()
        }
    )


def _refusal_of_attaching(
    ceiling: MachineFileAccessCeiling, surface_ids: Iterable[int]
) -> MachineFileAccessDeniedError | None:
    """The ceiling's refusal of the surfaces judged together, each on its own rows: a file reached twice counts once.

    The wording of what `_surfaces_refused_anew` found, judged by the same ceiling.
    """
    return ceiling._refusal_of_each(
        ({}, resolve_list(rows)) for rows in _surface_rows(surface_ids).values()
    )
