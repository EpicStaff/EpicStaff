"""Which of an agent's surfaces reach its realtime chat.

A leaf: the file access checks (`machine_file_access.default_surfaces`) read the rule
here without importing the realtime service, which imports the surface serializers.
"""

from collections.abc import Iterable

from agents.models.agent_models import SurfacePlace


def _surfaces_reaching_realtime(
    default_rows: Iterable[tuple[int, str]], owned_surface_ids: Iterable[int]
) -> list[int]:
    """The surfaces a realtime chat with an agent gets, by id: the one rule of which do.

    Its default surfaces placed for all or realtime, then the surfaces it owns that have
    no default-surface row. Any row for a surface, whatever its place, opts an owned
    surface out of that implicit "all", even one scoping it to chat or flow.

    Args:
        default_rows: The agent's default-surface rows as (surface id, place).
        owned_surface_ids: The surfaces the agent owns, in the order they are combined.
    """
    default_rows = list(default_rows)
    explicit_surface_ids = {surface_id for surface_id, _ in default_rows}
    return [
        *(
            surface_id
            for surface_id, place in default_rows
            if place in (SurfacePlace.ALL, SurfacePlace.REALTIME)
        ),
        *(surface_id for surface_id in owned_surface_ids if surface_id not in explicit_surface_ids),
    ]
