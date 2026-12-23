"""The file access rows an agent's realtime chat gets from its default and owned surfaces.

Setting an agent's default surfaces, or handing a surface to a new owner agent, is
judged by what the surfaces then reaching the chat newly allow it, merged (spec 8.2),
and as giving it everything when it newly allows a tool using storage there; taking a
surface from its owner counts as giving up its denies. A surface that newly reaches the
chat is also judged on its own: what it allows needs the saver's actions even where
another surface of the chat already allows it. Which surfaces reach it is the realtime
service's rule (`_surfaces_reaching_realtime`); before and after are both read through
it, so a change of place is judged as the chat sees it. A recycle-bin restore of a
surface or an agent is judged here too: what it gives back to realtime chats and to the
task and agent nodes, live or in the bin, that list a restored surface.
"""

from collections.abc import Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass

from agents.models.agent_models import AgentDefaultSurface, AgentDefinition
from agents.models.surface_models import Surface
from agents.services.realtime_surface_reach import _surfaces_reaching_realtime
from django.db.models import Model, Q
from tables.services.machine_file_access.ceiling import (
    MachineFileAccessCeiling,
    _ceiling_for_user,
    _judged_change,
)
from tables.services.machine_file_access.file_access_entries import FileAccessRow
from tables.services.machine_file_access.file_access_resolution import (
    ResolvedAccess,
    resolve_surfaces,
)
from tables.services.machine_file_access.rows import (
    _INLINE_SURFACE_ROWS,
    _ROW_COLUMNS,
    _attached_anew,
    _detached,
    _rows_in,
    _storage_tools_by_node,
    _storage_tools_by_surface,
    _surface_rows,
    _tools_in,
)


def _assert_agent_default_surfaces_may_be_set(
    ceiling: MachineFileAccessCeiling, agent: Model | None, items: list[Mapping]
) -> None:
    """Check setting an agent's default surfaces against the rows they give its realtime chat.

    What the surfaces reaching the chat give it, merged, is compared before and after:
    only what it newly allows needs the saver's actions (`newly_allowed`: a new allow, or
    a deny taken away from under an allow), so placing a surface for flows only gives
    nothing, and moving it to realtime is checked. A surface that stops reaching the
    chat gives up its denies: each needs the actions it held back, whatever the chat's
    other surfaces allow. Runs before anything is written.

    Args:
        agent: The stored agent, or None when the save creates it.
        items: The validated default surfaces, each a `surface` and its `place`.

    Raises:
        MachineFileAccessDeniedError: The saver lacks an action the change makes reachable.
    """
    default_rows, owned_ids = _realtime_inputs(agent)
    before_ids = _reaching(default_rows, owned_ids)
    after_ids = _reaching([(item["surface"].pk, item["place"]) for item in items], owned_ids)
    rows_by_surface = _surface_rows({*before_ids, *after_ids})
    tools = _storage_tools_by_surface({*before_ids, *after_ids})
    ceiling._assert_may_change(
        before=resolve_surfaces(_rows_in(rows_by_surface, before_ids)),
        after=resolve_surfaces(_rows_in(rows_by_surface, after_ids)),
        code_runs_anew=bool(_tools_in(tools, after_ids) - _tools_in(tools, before_ids)),
        lists=_attached_anew(rows_by_surface, before_ids, after_ids),
        lists_giving_up_denies=_detached(rows_by_surface, before_ids, after_ids),
    )


def _assert_new_owner_may_get(
    ceiling: MachineFileAccessCeiling,
    owner: Model,
    surface_id: int | None,
    rows: list[FileAccessRow],
    storage_tools: set[int],
) -> None:
    """Check giving a surface to `owner`: its rows and tools, as saved, may now reach the owner's chat.

    A new surface has no default-surface row, so owning it reaches the chat at once.

    Args:
        surface_id: The surface, or None when the save creates it.
        storage_tools: The tools using storage the surface allows once saved.

    Raises:
        MachineFileAccessDeniedError: The saver lacks an action a row new to the chat needs.
    """
    default_rows, owned_ids = _realtime_inputs(owner)
    before_ids = _reaching(default_rows, owned_ids)
    after_ids = _reaching(default_rows, [*owned_ids, surface_id])
    stored_ids = {*before_ids, *after_ids} - {None}
    stored_rows = _surface_rows(stored_ids)
    rows_after = {**stored_rows, surface_id: rows}
    tools = _storage_tools_by_surface(stored_ids)
    ceiling._assert_may_change(
        before=resolve_surfaces(_rows_in(stored_rows, before_ids)),
        after=resolve_surfaces(_rows_in(rows_after, after_ids)),
        code_runs_anew=bool(
            _tools_in({**tools, surface_id: storage_tools}, after_ids)
            - _tools_in(tools, before_ids)
        ),
        lists=_attached_anew(rows_after, before_ids, after_ids),
        lists_giving_up_denies=_detached(stored_rows, before_ids, after_ids),
    )


def _assert_old_owner_may_lose(
    ceiling: MachineFileAccessCeiling, owner: Model, surface_id: int
) -> None:
    """Check taking a stored surface from `owner`: its rows, denies included, leave the owner's chat.

    Judged as binning it is: a deny it takes away frees what it held back, whether or
    not another surface reaching the chat allows it (`given_up_denies`).

    Raises:
        MachineFileAccessDeniedError: The saver lacks an action a deny of the surface holds back.
    """
    default_rows, owned_ids = _realtime_inputs(owner)
    before_ids = _reaching(default_rows, owned_ids)
    after_ids = _reaching(default_rows, [pk for pk in owned_ids if pk != surface_id])
    rows_by_surface = _surface_rows(before_ids)
    ceiling._assert_may_change(
        before=resolve_surfaces(_rows_in(rows_by_surface, before_ids)),
        after=resolve_surfaces(_rows_in(rows_by_surface, after_ids)),
        code_runs_anew=False,
        lists_giving_up_denies=_detached(rows_by_surface, before_ids, after_ids),
    )


def _assert_restore_may_give_back_file_access(user, org_id: int, root: Model) -> None:
    """Check a recycle-bin restore of a surface or an agent against what it gives machines back.

    The restore brings back every surface, agent and default-surface row binned in the
    root's batch. Each agent that is live or comes back, and whose chat a surface of the
    batch reaches or which comes back itself, is judged as one machine: the rows reaching
    its chat now against those reaching it after the restore, as a save of its default
    surfaces is (`_judged_change`: a tool using storage the restore newly allows there
    makes every row after new; each surface the chat gets back is judged on its own as
    well). So is each task or agent node that lists a surface of the batch, live or in
    the bin: binning a surface keeps the links of nodes already in the bin, and
    restoring their flow, which is not file-checked, brings such a node back still
    listing the surface. The bin resource's hook
    (`BinResource`); all or nothing.

    Restoring a python tool needs no such check: binning it deletes its connections to
    surfaces for good (`BaseSurfacePythonTool.soft_delete_reference_fields`), so its
    restore allows it nowhere.

    Raises:
        MachineFileAccessDeniedError: The restorer lacks an action the restore gives back.
    """
    batch = root.soft_delete_batch
    if batch is None:
        return
    in_batch_or_live = Q(active=True) | Q(soft_delete_batch=batch)
    surface_owners = dict(
        Surface.all_objects.filter(soft_delete_batch=batch).values_list("pk", "owner_agent_id")
    )
    agent_ids = {owner for owner in surface_owners.values() if owner is not None}
    agent_ids |= set(
        AgentDefinition.all_objects.filter(soft_delete_batch=batch).values_list("pk", flat=True)
    )
    agents = AgentDefinition.all_objects.filter(in_batch_or_live, pk__in=agent_ids)
    restored = _SurfaceContent.of(surface_owners, include_binned=True)
    refusal = _ceiling_for_user(user, org_id)._refusal_of_each(
        [
            *(
                change
                for agent in agents
                for change in _realtime_changes_of_restore(agent, in_batch_or_live, restored)
            ),
            *_node_changes_of_restore(surface_owners, restored),
        ]
    )
    if refusal is not None:
        raise refusal


@dataclass(frozen=True)
class _SurfaceContent:
    """What surfaces give a machine, by surface id: their rows and the tools using storage they allow."""

    rows: Mapping[int, list[FileAccessRow]]
    storage_tools: Mapping[int, set[int]]

    @classmethod
    def of(cls, surface_ids: Iterable[int], *, include_binned: bool = False) -> "_SurfaceContent":
        """Read in two queries; with `include_binned`, surfaces in the recycle bin give theirs too."""
        surface_ids = set(surface_ids)
        return cls(
            rows=_surface_rows(surface_ids, include_binned=include_binned),
            storage_tools=_storage_tools_by_surface(surface_ids, include_binned=include_binned),
        )


def _restore_changes(
    *,
    surface_ids_before: Iterable[int],
    surface_ids_after: Iterable[int],
    live: _SurfaceContent,
    restored: _SurfaceContent,
    own_rows: Sequence[FileAccessRow] = (),
    own_storage_tools: AbstractSet[int] = frozenset(),
) -> list[tuple[ResolvedAccess, ResolvedAccess]]:
    """One machine's changes a restore makes, judged as a save giving it the restored surfaces.

    Its rows now are its own and those `live` surfaces among `surface_ids_before` give;
    after, those of `surface_ids_after`, the restored surfaces giving theirs. A tool
    using storage newly allowed makes every row after new (`_judged_change`), and each
    surface the machine gets back is judged on its own too. No query.
    """
    surface_ids_before, surface_ids_after = list(surface_ids_before), list(surface_ids_after)
    rows_after = {**live.rows, **restored.rows}
    tools_after = {**live.storage_tools, **restored.storage_tools}
    return [
        _judged_change(
            resolve_surfaces([*_rows_in(live.rows, surface_ids_before), own_rows]),
            resolve_surfaces([*_rows_in(rows_after, surface_ids_after), own_rows]),
            code_runs_anew=bool(
                (own_storage_tools | _tools_in(tools_after, surface_ids_after))
                - (own_storage_tools | _tools_in(live.storage_tools, surface_ids_before))
            ),
        ),
        *_attached_anew(rows_after, surface_ids_before, surface_ids_after),
    ]


def _node_changes_of_restore(
    surface_ids: Iterable[int], restored: _SurfaceContent
) -> list[tuple[ResolvedAccess, ResolvedAccess]]:
    """The changes of each task or agent node listing one of these binned surfaces.

    Nodes in the recycle bin count, with their binned own-surface rows and tools, as
    `tool_lock.node_machines` counts them: restoring their flow brings them back
    still listing the surface, unchecked. A node's rows are those of the surfaces in its
    `surface_list` and of its own surface. Now, a binned surface gives nothing; after,
    the restored surfaces give theirs. Three queries per node model, two for the live
    surfaces the nodes list.
    """
    surface_ids = set(surface_ids)
    if not surface_ids:
        return []
    surface_ids_by_node: dict[tuple[type[Model], int], set[int]] = {}
    inline_rows_by_node: dict[tuple[type[Model], int], list[FileAccessRow]] = {}
    inline_tools_by_node: dict[tuple[type[Model], int], set[int]] = {}
    for model, (item_model, node_path) in _INLINE_SURFACE_ROWS.items():
        listing = model.all_objects.filter(surface_list__in=surface_ids).values("pk")
        for node_id, surface_id in model.all_objects.filter(pk__in=listing).values_list(
            "pk", "surface_list"
        ):
            surface_ids_by_node.setdefault((model, node_id), set()).add(surface_id)
        for node_id, *row in item_model.all_objects.filter(
            **{f"{node_path}__in": listing}
        ).values_list(node_path, *_ROW_COLUMNS):
            inline_rows_by_node.setdefault((model, node_id), []).append(tuple(row))
        node_ids = [node_id for node_model, node_id in surface_ids_by_node if node_model is model]
        for node_id, tools in _storage_tools_by_node(model, node_ids, include_binned=True).items():
            inline_tools_by_node[(model, node_id)] = tools
    live = _SurfaceContent.of({pk for ids in surface_ids_by_node.values() for pk in ids})
    return [
        change
        for node, listed in surface_ids_by_node.items()
        for change in _restore_changes(
            surface_ids_before=listed - surface_ids,
            surface_ids_after=listed,
            live=live,
            restored=restored,
            own_rows=inline_rows_by_node.get(node, []),
            own_storage_tools=inline_tools_by_node.get(node, set()),
        )
    ]


def _realtime_changes_of_restore(
    agent: Model, in_batch_or_live: Q, restored: _SurfaceContent
) -> list[tuple[ResolvedAccess, ResolvedAccess]]:
    """The changes the restore makes to `agent`'s chat. Four queries."""
    default_rows = list(
        AgentDefaultSurface.all_objects.filter(
            in_batch_or_live, agent_definition=agent
        ).values_list("surface_id", "place", "active")
    )
    owned = list(
        Surface.all_objects.filter(in_batch_or_live, owner_agent=agent).values_list("pk", "active")
    )
    before_ids = _reaching(
        [(surface_id, place) for surface_id, place, active in default_rows if active],
        [surface_id for surface_id, active in owned if active],
    )
    after_ids = _reaching(
        [(surface_id, place) for surface_id, place, _ in default_rows],
        [surface_id for surface_id, _ in owned],
    )
    return _restore_changes(
        surface_ids_before=before_ids,
        surface_ids_after=after_ids,
        live=_SurfaceContent.of({*before_ids, *after_ids}),
        restored=restored,
    )


def _realtime_inputs(agent: Model | None) -> tuple[list[tuple[int, str]], list[int]]:
    """The agent's stored default-surface rows as (surface id, place) and its owned surfaces."""
    if agent is None:
        return [], []
    default_rows = list(
        AgentDefaultSurface.objects.filter(agent_definition=agent).values_list(
            "surface_id", "place"
        )
    )
    return default_rows, list(agent.owned_surfaces.values_list("pk", flat=True))


def _reaching(default_rows, owned_ids) -> list[int]:
    return _surfaces_reaching_realtime(default_rows, owned_ids)
