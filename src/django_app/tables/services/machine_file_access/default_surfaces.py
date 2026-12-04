"""The file access rows an agent's realtime chat gets from its default and owned surfaces.

Setting an agent's default surfaces, or handing a surface to a new owner agent, counts
as adding the rows that then reach the chat (spec 8.2), and as adding every row of the
chat when it newly allows a tool using storage there; taking a surface from its owner
counts as taking its denies away. Which surfaces reach it is the realtime service's rule
(`_surfaces_reaching_realtime`); before and after are both read through it, so a change
of place is judged as the chat sees it. A recycle-bin restore of a surface or an agent is
judged here too: what it gives back to realtime chats and to the live task and agent
nodes that still list a restored surface.
"""

from collections.abc import Iterable, Mapping

from agents.models.agent_models import AgentDefaultSurface, AgentDefinition
from agents.models.surface_models import Surface
from agents.services.realtime_surface_reach import _surfaces_reaching_realtime
from django.db.models import Model, Q
from tables.services.machine_file_access.ceiling import (
    MachineFileAccessCeiling,
    _ceiling_for_user,
)
from tables.services.machine_file_access.compiler import FileAccessRow
from tables.services.machine_file_access.rows import (
    _INLINE_SURFACE_ROWS,
    _ROW_COLUMNS,
    _rows_in,
    _storage_tools_by_surface,
    _surface_rows,
    _tools_in,
)


def _assert_agent_default_surfaces_may_be_set(
    ceiling: MachineFileAccessCeiling, agent: Model | None, items: list[Mapping]
) -> None:
    """Check setting an agent's default surfaces against the rows they give its realtime chat.

    The rows of the surfaces reaching the chat are compared as one set before and after:
    only what becomes reachable needs the saver's actions (`_newly_granted`: a new allow,
    or a deny taken away from under an allow), so placing a surface for flows only gives
    nothing, and moving it to realtime is checked. Runs before anything is
    written.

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
        before=_rows_in(rows_by_surface, before_ids),
        after=_rows_in(rows_by_surface, after_ids),
        code_runs_anew=bool(_tools_in(tools, after_ids) - _tools_in(tools, before_ids)),
    )


def _assert_new_owner_may_get(
    ceiling: MachineFileAccessCeiling,
    owner: Model,
    surface_id: int,
    rows: list[FileAccessRow],
    storage_tools: set[int],
) -> None:
    """Check handing a stored surface to `owner`: its rows and tools, as saved, may now reach the owner's chat.

    Args:
        storage_tools: The tools using storage the surface allows once saved.

    Raises:
        MachineFileAccessDeniedError: The saver lacks an action a row new to the chat needs.
    """
    default_rows, owned_ids = _realtime_inputs(owner)
    before_ids = _reaching(default_rows, owned_ids)
    after_ids = _reaching(default_rows, [*owned_ids, surface_id])
    stored_rows = _surface_rows({*before_ids, *after_ids})
    tools = _storage_tools_by_surface({*before_ids, *after_ids})
    ceiling._assert_may_change(
        before=_rows_in(stored_rows, before_ids),
        after=_rows_in({**stored_rows, surface_id: rows}, after_ids),
        code_runs_anew=bool(
            _tools_in({**tools, surface_id: storage_tools}, after_ids)
            - _tools_in(tools, before_ids)
        ),
    )


def _assert_old_owner_may_lose(
    ceiling: MachineFileAccessCeiling, owner: Model, surface_id: int
) -> None:
    """Check taking a stored surface from `owner`: its rows, denies included, leave the owner's chat.

    Judged as binning it is: a deny it takes away frees what it held back, even when the
    allow comes from another surface reaching the chat (`meets_unseen_allows`).

    Raises:
        MachineFileAccessDeniedError: The saver lacks an action a deny of the surface holds back.
    """
    default_rows, owned_ids = _realtime_inputs(owner)
    before_ids = _reaching(default_rows, owned_ids)
    after_ids = _reaching(default_rows, [pk for pk in owned_ids if pk != surface_id])
    rows_by_surface = _surface_rows(before_ids)
    refusal = ceiling._refusal_of_each(
        [(_rows_in(rows_by_surface, before_ids), _rows_in(rows_by_surface, after_ids))],
        meets_unseen_allows=True,
    )
    if refusal is not None:
        raise refusal


def _assert_restore_may_give_back_file_access(user, org_id: int, root: Model) -> None:
    """Check a recycle-bin restore of a surface or an agent against what it gives machines back.

    The restore brings back every surface, agent and default-surface row binned in the
    root's batch. Each agent that is live or comes back, and whose chat a surface of the
    batch reaches or which comes back itself, is judged as one machine: the rows reaching
    its chat now against those reaching it after the restore (`_newly_granted`). So is
    each live task or agent node that lists a surface of the batch: binning a surface
    keeps the links of nodes already in the bin, and restoring their flow brings such a
    node back still listing the binned surface. The bin resource's hook (`BinResource`);
    all or nothing.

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
    restored_rows = _surface_rows(surface_owners, include_binned=True)
    refusal = _ceiling_for_user(user, org_id)._refusal_of_each(
        [
            *(
                _realtime_change_of_restore(agent, in_batch_or_live, restored_rows)
                for agent in agents
            ),
            *_node_changes_of_restore(surface_owners, restored_rows),
        ]
    )
    if refusal is not None:
        raise refusal


def _node_changes_of_restore(
    surface_ids: Iterable[int], restored_rows: Mapping[int, list[FileAccessRow]]
) -> list[tuple[list[FileAccessRow], list[FileAccessRow]]]:
    """Each live task or agent node listing one of these binned surfaces: its rows now and after.

    A node's rows are those of the surfaces in its `surface_list` and of its own surface.
    Now, a binned surface gives nothing; after, the restored surfaces give `restored_rows`.
    Two queries per node model, one for the live surfaces' rows.
    """
    surface_ids = set(surface_ids)
    if not surface_ids:
        return []
    surface_ids_by_node: dict[tuple[type[Model], int], set[int]] = {}
    inline_rows_by_node: dict[tuple[type[Model], int], list[FileAccessRow]] = {}
    for model, (item_model, node_path) in _INLINE_SURFACE_ROWS.items():
        listing = model.objects.filter(surface_list__in=surface_ids).values("pk")
        for node_id, surface_id in model.objects.filter(pk__in=listing).values_list(
            "pk", "surface_list"
        ):
            surface_ids_by_node.setdefault((model, node_id), set()).add(surface_id)
        for node_id, *row in item_model.objects.filter(**{f"{node_path}__in": listing}).values_list(
            node_path, *_ROW_COLUMNS
        ):
            inline_rows_by_node.setdefault((model, node_id), []).append(tuple(row))
    live_rows = _surface_rows({pk for ids in surface_ids_by_node.values() for pk in ids})
    rows_after = {**live_rows, **restored_rows}
    return [
        (
            [*_rows_in(live_rows, listed), *inline_rows_by_node.get(node, ())],
            [*_rows_in(rows_after, listed), *inline_rows_by_node.get(node, ())],
        )
        for node, listed in surface_ids_by_node.items()
    ]


def _realtime_change_of_restore(
    agent: Model, in_batch_or_live: Q, restored_rows: Mapping[int, list[FileAccessRow]]
) -> tuple[list[FileAccessRow], list[FileAccessRow]]:
    """The rows reaching `agent`'s chat now and after the restore, as (before, after)."""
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
    live_rows = _surface_rows({*before_ids, *after_ids})
    return (
        _rows_in(live_rows, before_ids),
        _rows_in({**live_rows, **restored_rows}, after_ids),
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
