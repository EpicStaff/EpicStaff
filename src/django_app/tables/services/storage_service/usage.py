from collections import defaultdict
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
from agents.models.surface_models import StorageAccess
from django.db.models import Model, Q, QuerySet
from rbac.access.entity_permissions.kinds import FILE_ACCESS_FLAGS
from tables.models import Graph, StorageFile
from tables.services.machine_file_access.node_lists import _MACHINE_SLOTS
from tables.services.machine_file_access.rows import _INLINE_SURFACE_ROWS

# The path from an inline surface's storage row to its task or agent node.
_NODE_PATHS = dict(_INLINE_SURFACE_ROWS.values())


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
    rows of `org_id` count. Session outputs are not reported. A flow is reported when a
    live node of it names an affected file in its file access list or owns an inline
    surface naming one; an agent when such a task or agent node runs it.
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
    """The live flows of `org_id` whose live nodes reach one of `storage_files`, as one query.

    A node reaches a file when its own file access list names it, or, for a task or agent
    node, when its inline surface does. Shared surfaces are reported as surfaces.
    """
    node_list_flows = (
        Q(
            pk__in=model._default_manager.filter(
                **{f"{slot.list_field}__storage_items__storage_file__in": storage_files}
            ).values("graph_id")
        )
        for model, slots in _MACHINE_SLOTS.items()
        for slot in slots
    )
    inline_surface_flows = (
        Q(pk__in=_inline_surface_links(item_model, storage_files).values(f"{node_path}__graph_id"))
        for item_model, node_path in _NODE_PATHS.items()
    )
    return Graph.objects.filter(org_id=org_id).filter(
        reduce(or_, (*node_list_flows, *inline_surface_flows))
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


_FLAG_COLUMNS = tuple(flag.field_name for flag in FILE_ACCESS_FLAGS)
_FILE_COLUMNS = ("storage_file_id", "storage_file__path", "storage_file__item_type")


def _flow_storage_access_summary(graph: Graph) -> list[dict]:
    """Every file and folder the live nodes of `graph` may act on, with each node and its actions.

    One query per machine family: each code node slot, File Extractor and Audio node
    list, and for task and agent nodes their inline surface and their listed surfaces.
    A node's actions on a row are the flags some row of one of its machines allows and
    no row of that machine denies (deny wins, as the run combines them); the actions of
    its machines are joined. A node left with no action on a file is not listed, nor a
    file no node acts on. Files come ordered by path, nodes by type, name and id.

    Returns:
        `[{"storage_file", "path", "item_type", "nodes": [{"node_type", "node_id",
        "node_name", "actions"}]}]`; `actions` uses the flag names (`list`, `view`,
        `edit`, `delete`).
    """
    # (node type, node id, machine) -> file id -> flag -> the values its rows give it.
    flag_values: defaultdict = defaultdict(lambda: defaultdict(lambda: defaultdict(set)))
    node_names: dict[tuple[str, int], str] = {}
    files: dict[int, tuple[str, str]] = {}
    for node_type, machine, rows in _machine_rows(graph):
        for node_id, node_name, file_id, path, item_type, *values in rows:
            node_names[(node_type, node_id)] = node_name
            files[file_id] = (path, item_type)
            for flag, value in zip(FILE_ACCESS_FLAGS, values, strict=True):
                flag_values[(node_type, node_id, machine)][file_id][flag.action_name].add(value)

    actions: defaultdict = defaultdict(lambda: defaultdict(set))
    for (node_type, node_id, _machine), by_file in flag_values.items():
        for file_id, by_flag in by_file.items():
            actions[file_id][(node_type, node_id)].update(
                action
                for action, given in by_flag.items()
                if StorageAccess.ALLOW in given and StorageAccess.DENY not in given
            )

    action_order = [flag.action_name for flag in FILE_ACCESS_FLAGS]
    summary = []
    for file_id, (path, item_type) in sorted(files.items(), key=lambda item: item[1][0]):
        nodes = [
            {
                "node_type": node_type,
                "node_id": node_id,
                "node_name": node_names[(node_type, node_id)],
                "actions": [action for action in action_order if action in node_actions],
            }
            for (node_type, node_id), node_actions in sorted(
                actions[file_id].items(),
                key=lambda item: (item[0][0], node_names[item[0]], item[0][1]),
            )
            if node_actions
        ]
        if nodes:
            summary.append(
                {"storage_file": file_id, "path": path, "item_type": item_type, "nodes": nodes}
            )
    return summary


def _machine_rows(graph: Graph):
    """Yield `(node type, machine, rows)` per machine family of `graph`'s live nodes.

    Each row is `(node id, node name, file id, path, item type, *flags)`.
    """
    for model, slots in _MACHINE_SLOTS.items():
        for slot in slots:
            prefix = f"{slot.list_field}__storage_items__"
            yield (
                model.__name__,
                slot.list_field,
                model._default_manager.filter(graph=graph)
                .filter(**{f"{prefix}isnull": False})
                .values_list(
                    "pk",
                    "node_name",
                    *(f"{prefix}{column}" for column in (*_FILE_COLUMNS, *_FLAG_COLUMNS)),
                ),
            )
    for model, (item_model, node_path) in _INLINE_SURFACE_ROWS.items():
        surface_path = node_path.rpartition("__")[0]
        # The inline surface and the listed surfaces are one machine: the run combines them.
        yield (
            model.__name__,
            "surfaces",
            item_model.objects.filter(
                **{
                    f"{node_path}__graph": graph,
                    f"{node_path}__active": True,
                    f"{surface_path}__active": True,
                }
            ).values_list(
                f"{node_path}__id", f"{node_path}__node_name", *_FILE_COLUMNS, *_FLAG_COLUMNS
            ),
        )
        prefix = "surface_list__storage_items__"
        yield (
            model.__name__,
            "surfaces",
            model._default_manager.filter(
                graph=graph,
                surface_list__active=True,
                surface_list__storage_items__active=True,
            ).values_list(
                "pk",
                "node_name",
                *(f"{prefix}{column}" for column in (*_FILE_COLUMNS, *_FLAG_COLUMNS)),
            ),
        )
