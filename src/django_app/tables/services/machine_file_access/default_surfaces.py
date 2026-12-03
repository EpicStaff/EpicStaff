"""The file access rows an agent's realtime chat gets from its default and owned surfaces.

Setting an agent's default surfaces, or handing a surface to a new owner agent, counts
as adding the rows that then reach the chat (spec 8.2). Which surfaces reach it is the
realtime service's rule (`_surfaces_reaching_realtime`); before and after are both
read through it, so a change of place is judged as the chat sees it.
"""

from collections.abc import Mapping

from agents.models.agent_models import AgentDefaultSurface
from django.db.models import Model
from tables.services.machine_file_access.ceiling import MachineFileAccessCeiling
from tables.services.machine_file_access.compiler import FileAccessRow
from tables.services.machine_file_access.rows import _rows_in, _surface_rows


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
    ceiling.assert_may_set(
        before=_rows_in(rows_by_surface, before_ids), after=_rows_in(rows_by_surface, after_ids)
    )


def _assert_new_owner_may_get(
    ceiling: MachineFileAccessCeiling, owner: Model, surface_id: int, rows: list[FileAccessRow]
) -> None:
    """Check handing a stored surface to `owner`: its rows, as saved, may now reach the owner's chat.

    Raises:
        MachineFileAccessDeniedError: The saver lacks an action a row new to the chat needs.
    """
    default_rows, owned_ids = _realtime_inputs(owner)
    before_ids = _reaching(default_rows, owned_ids)
    after_ids = _reaching(default_rows, [*owned_ids, surface_id])
    stored_rows = _surface_rows({*before_ids, *after_ids})
    ceiling.assert_may_set(
        before=_rows_in(stored_rows, before_ids),
        after=_rows_in({**stored_rows, surface_id: rows}, after_ids),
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
    # NOTE: imported here: the realtime service imports the surface serializers, which
    # import this package.
    from tables.services.realtime_surface_service import _surfaces_reaching_realtime

    return _surfaces_reaching_realtime(default_rows, owned_ids)
