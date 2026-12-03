"""The file access rows surfaces give agents: a surface's own rows and the surfaces of a node.

Attaching a surface counts as adding its rows (spec 8.2), so every place that attaches
one, a node save, a copy or an import, is judged here.
"""

from collections.abc import Iterable

from agents.models.agent_models import AgentDefaultSurface
from agents.models.surface_models import StorageAccess, SurfaceStorageItem
from django.db.models import Model
from tables.services.machine_file_access.ceiling import MachineFileAccessCeiling
from tables.services.machine_file_access.default_surfaces import (
    _assert_new_owner_may_get,
    _assert_old_owner_may_lose,
)
from tables.services.machine_file_access.errors import MachineFileAccessDeniedError
from tables.services.machine_file_access.rows import (
    _INLINE_SURFACE_ROWS,
    _assert_fits,
    _rows_in,
    _rows_of,
    _rows_of_data,
    _surface_rows,
)
from tables.services.machine_file_access.stored_rows import _StoredNodeRows


def _assert_node_surfaces_may_be_set(
    ceiling: MachineFileAccessCeiling,
    model: type[Model],
    node: Model | None,
    validated_data: dict,
    stored_rows: _StoredNodeRows,
) -> None:
    """Check a task or agent node's save against the rows its surfaces give its agent.

    The rows of every surface in the node's `surface_list` and of its own surface are
    compared as one set before and after the save: only what becomes reachable needs the
    saver's actions (`_newly_granted`: a new allow, or a deny taken away from under an
    allow), so attaching a surface with rows the saver does not hold is refused and an
    unchanged node always saves. The node's own surface, when the save carries
    it, must fit one credential. Runs before anything is written; the stored rows
    come from `stored_rows`.

    Raises:
        MachineFileAccessTooLargeError: The node's own surface does not fit one credential.
        MachineFileAccessDeniedError: The saver lacks an action the save makes reachable.
    """
    if "surface_list" not in validated_data and "inline_surface" not in validated_data:
        return
    stored_surface_ids = set() if node is None else stored_rows.surface_ids(model, node)
    stored_inline_rows = [] if node is None else stored_rows.inline_rows(model, node)
    surface_ids = (
        {surface.pk for surface in validated_data["surface_list"]}
        if "surface_list" in validated_data
        else stored_surface_ids
    )
    inline_rows = stored_inline_rows
    if "inline_surface" in validated_data:
        inline_data = validated_data["inline_surface"]
        inline_rows = _rows_of_data(inline_data.get("storage_items", []) if inline_data else [])
        _assert_fits(inline_rows)
    surface_rows = stored_rows.rows_by_surface(stored_surface_ids | surface_ids)
    ceiling.assert_may_set(
        before=[*_rows_in(surface_rows, stored_surface_ids), *stored_inline_rows],
        after=[*_rows_in(surface_rows, surface_ids), *inline_rows],
    )


def _assert_surface_rows_may_be_set(
    ceiling: MachineFileAccessCeiling, surface: Model | None, validated_data: dict
) -> None:
    """Check a surface save against the rows it gives: each agent using it gets them.

    Its own rows, when the save carries them, must fit one credential and need the
    saver's actions for what they newly make reachable. The surface is one list among
    others its agents combine, so a deny it gives up needs the action it denied, even
    when the allow it held back comes from another surface. Handing a stored surface to
    another owner agent, or to none, takes its rows, denies included, from the old
    owner's realtime chat (`_assert_old_owner_may_lose`) and gives the new owner's chat
    its rows as saved (`_assert_new_owner_may_get`). Runs before anything is written.

    Raises:
        MachineFileAccessTooLargeError: The rows do not fit one credential.
        MachineFileAccessDeniedError: The saver lacks an action the save makes reachable.
    """
    stored = [] if surface is None else _rows_of(SurfaceStorageItem.objects.filter(surface=surface))
    rows = stored
    if "storage_items" in validated_data:
        rows = _rows_of_data(validated_data["storage_items"])
        _assert_fits(rows)
        refusal = ceiling._refusal_of_each([(stored, rows)], meets_unseen_allows=True)
        if refusal is not None:
            raise refusal
    # A new surface needs no owner check: every row of it was checked as added above.
    if surface is None or "owner_agent" not in validated_data:
        return
    new_owner = validated_data["owner_agent"]
    if (None if new_owner is None else new_owner.pk) == surface.owner_agent_id:
        return
    if surface.owner_agent_id is not None:
        _assert_old_owner_may_lose(ceiling, surface.owner_agent, surface.pk)
    if new_owner is not None:
        _assert_new_owner_may_get(ceiling, new_owner, surface.pk, rows)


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
    then the ceiling's queries for each surface that grants something.
    """
    rows_by_surface = _surface_rows(surface_ids)
    return {
        surface_id
        for surface_id, rows in rows_by_surface.items()
        if ceiling.refusal(before=(), after=rows) is not None
    }


def _refusal_of_attaching(
    ceiling: MachineFileAccessCeiling, surface_ids: Iterable[int]
) -> MachineFileAccessDeniedError | None:
    """The ceiling's refusal of the surfaces' rows judged together: a file reached twice counts once."""
    rows_by_surface = _surface_rows(surface_ids)
    return ceiling.refusal(before=(), after=_rows_in(rows_by_surface, rows_by_surface))
