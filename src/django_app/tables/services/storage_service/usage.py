from collections.abc import Iterable
from dataclasses import dataclass
from functools import reduce
from operator import or_

from agents.models import (
    AgentDefinition,
    AgentInlineSurfaceStorageItem,
    InlineSurfaceStorageItem,
    Surface,
    SurfaceStorageItem,
)
from django.db.models import Model, Q, QuerySet
from tables.models import Graph, GraphStorageFilePermission, StorageFile
from tables.services.machine_file_access.rows import _INLINE_SURFACE_ROWS

# The path from an inline surface's storage row to its task or agent node.
_NODE_PATHS = dict(_INLINE_SURFACE_ROWS.values())


@dataclass(frozen=True)
class _NodeSurfaceRows:
    """Where the task or agent nodes of one model reach storage rows through surfaces.

    Attributes:
        model: The node model.
        rows: The lookup from the node to its surfaces' storage rows.
        soft_deleted: Lookups from the node to what must be live (`active`).
    """

    model: type[Model]
    rows: str
    soft_deleted: tuple[str, ...]

    def live_nodes(self, **row_filters) -> QuerySet:
        """The live nodes with a live row matching `row_filters`, read through one join."""
        return self.model._default_manager.filter(
            **{f"{lookup}__active": True for lookup in self.soft_deleted},
            **{f"{self.rows}__{name}": value for name, value in row_filters.items()},
        )


# The inline surface and the listed surfaces of every task and agent node model: with the
# flow's Flow files, the one source of "which flows use which files" for the Files page
# and the delete warning.
_NODE_SURFACE_ROWS: tuple[_NodeSurfaceRows, ...] = tuple(
    _NodeSurfaceRows(model, f"{surfaces}__storage_items", (surfaces, f"{surfaces}__storage_items"))
    for model in _INLINE_SURFACE_ROWS
    for surfaces in ("inline_surface", "surface_list")
)


@dataclass(frozen=True)
class StorageUsage:
    """Live flows, surfaces and agents holding a link to the rows a delete would bin.

    Each list holds distinct `{"id", "name"}` dicts ordered by name, then id.
    """

    flows: list[dict]
    surfaces: list[dict]
    agents: list[dict]


def find_storage_usage(org_id: int, paths: Iterable[str]) -> StorageUsage:
    """Find what deleting `paths` would unlink, without changing anything.

    Mirrors StorageFileSync.on_soft_delete: a path naming a live file means that
    file only, any other path means the folder row and everything under it. Only live
    rows of `org_id` count. Session outputs are not reported. A flow is reported when it
    uses an affected file (`_flows_using`); an agent when a live task or agent node whose
    inline surface names one runs it.
    The number of queries does not depend on how many paths are given.
    """
    affected_files = _affected_files(org_id, list(paths))
    task_node_links = _inline_surface_links(InlineSurfaceStorageItem, affected_files)
    agent_node_links = _inline_surface_links(AgentInlineSurfaceStorageItem, affected_files)
    return StorageUsage(
        flows=_named(_flows_using(org_id, affected_files)),
        surfaces=_named(
            Surface.objects.filter(
                org_id=org_id,
                pk__in=SurfaceStorageItem.objects.filter(storage_file__in=affected_files).values(
                    "surface_id"
                ),
            )
        ),
        agents=_named(
            AgentDefinition.objects.filter(org_id=org_id).filter(
                Q(pk__in=task_node_links.values("inline_surface__task_node__agent_definition_id"))
                | Q(
                    pk__in=agent_node_links.values(
                        "agent_inline_surface__agent_node__agent_definition_id"
                    )
                )
            )
        ),
    )


def _flows_using(org_id: int, storage_files: QuerySet) -> QuerySet:
    """The live flows of `org_id` using one of `storage_files`, as one query.

    A flow uses a file when one of its Flow files rows names it, or a live row of a live
    task or agent node's inline surface or of a live surface such a node lists names it.
    Any surface row counts, a row that only denies included: deleting the file deletes
    that row, which can widen what the node reaches through a folder row above it.
    """
    return Graph.objects.filter(org_id=org_id).filter(
        reduce(
            or_,
            (
                Q(
                    pk__in=GraphStorageFilePermission.objects.filter(
                        storage_file__in=storage_files
                    ).values("graph_id")
                ),
                *(
                    Q(pk__in=rows.live_nodes(storage_file__in=storage_files).values("graph_id"))
                    for rows in _NODE_SURFACE_ROWS
                ),
            ),
        )
    )


def _inline_surface_links(item_model: type[Model], storage_files: QuerySet) -> QuerySet:
    """The rows of live inline surfaces of live nodes that name one of `storage_files`."""
    node_path = _NODE_PATHS[item_model]
    surface_path = node_path.rpartition("__")[0]
    return item_model.objects.filter(
        storage_file__in=storage_files,
        **{f"{surface_path}__active": True, f"{node_path}__active": True},
    )


def _affected_files(org_id: int, paths: list[str]) -> QuerySet:
    live_files = StorageFile.objects.filter(org_id=org_id)
    clean_paths = {path.rstrip("/") for path in paths}
    live_file_paths = set(
        live_files.filter(path__in=clean_paths, item_type="file").values_list("path", flat=True)
    )
    affected = Q(pk__in=[])
    for path in paths:
        clean_path = path.rstrip("/")
        if not path.endswith("/") and clean_path in live_file_paths:
            affected |= Q(path=clean_path)
        else:
            affected |= Q(path__startswith=clean_path + "/")
    return live_files.filter(affected)


def _named(queryset: QuerySet) -> list[dict]:
    return list(queryset.order_by("name", "id").values("id", "name"))
