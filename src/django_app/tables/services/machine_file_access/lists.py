"""Every write of a machine's file access list, each under the delegation ceiling.

A node's own lists (code nodes, File Extractor and Audio nodes) are taken out of its
serializer's data, checked and written here; the rows a task or agent node reaches
through its surfaces, a surface's own rows and the rows a copy carries over are checked
here too. Reads for a run are the converter's (`converter_service`).
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import reduce
from operator import or_

from agents.models.agent_models import AgentDefaultSurface
from agents.models.surface_models import (
    AgentInlineSurfaceStorageItem,
    InlineSurfaceStorageItem,
    StorageAccess,
    SurfaceStorageItem,
)
from django.db.models import Model, Q, QuerySet
from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions.kinds import FILE_ACCESS_FLAGS
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.exceptions import OrgMembershipRequiredError
from tables.models.graph_models import (
    AgentNode,
    AudioTranscriptionNode,
    ClassificationDecisionTableNode,
    FileExtractorNode,
    PythonNode,
    TaskNode,
    WebhookTriggerNode,
)
from tables.models.node_storage_access_models import NodeStorageAccessItem, NodeStorageAccessList
from tables.services.machine_file_access.ceiling import DroppedFileAccess, MachineFileAccessCeiling
from tables.services.machine_file_access.compiler import FileAccessRow, MachineFileAccessCompiler
from tables.services.machine_file_access.errors import (
    MachineFileAccessDeniedError,
    _AttachedSurfacesCopyDeniedError,
)

# What a nested PythonCode changes about the run: its source, its entrypoint, the arguments
# it is called with and the environment it runs in (which is where its libraries come from).
PYTHON_CODE_STEERING_FIELDS: tuple[str, ...] = ("code", "entrypoint", "global_kwargs", "venv")

_FLAG_NAMES = tuple(flag.field_name for flag in FILE_ACCESS_FLAGS)
_ROW_COLUMNS = ("storage_file__path", "storage_file__item_type", *_FLAG_NAMES)

_compiler = MachineFileAccessCompiler()


@dataclass(frozen=True)
class _MachineSlot:
    """One machine of a node: its file access list and the fields that steer its code.

    Attributes:
        list_field: The node's `NodeStorageAccessList` field.
        steering_fields: Plain fields of the node that change what the code does or reads.
        code_fields: Nested PythonCode fields of the node that hold the code.
    """

    list_field: str
    steering_fields: tuple[str, ...] = ()
    code_fields: tuple[str, ...] = ()


# Every node model owning a file access list. Adding one: give the model its list field
# (`_storage_access_list_field`), add its slots here and the serializer mixin of
# `storage_access_list_serializers`, and copy the list in its copy handler.
_MACHINE_SLOTS: dict[type[Model], tuple[_MachineSlot, ...]] = {
    PythonNode: (_MachineSlot("storage_access_list", ("input_map",), ("python_code",)),),
    WebhookTriggerNode: (_MachineSlot("storage_access_list", code_fields=("python_code",)),),
    ClassificationDecisionTableNode: (
        _MachineSlot("pre_storage_access_list", ("pre_input_map",), ("pre_python_code",)),
        _MachineSlot("post_storage_access_list", ("post_input_map",), ("post_python_code",)),
    ),
    FileExtractorNode: (_MachineSlot("storage_access_list"),),
    AudioTranscriptionNode: (_MachineSlot("storage_access_list"),),
}

# The rows of a task or agent node's own (inline) surface: its storage item model and the
# path from a row to the node.
_INLINE_SURFACE_ROWS: dict[type[Model], tuple[type[Model], str]] = {
    TaskNode: (InlineSurfaceStorageItem, "inline_surface__task_node"),
    AgentNode: (AgentInlineSurfaceStorageItem, "agent_inline_surface__agent_node"),
}


def _file_ids_in_node_lists(graph: Model) -> set[int]:
    """The files the file access lists of `graph`'s live nodes name, in one query."""
    in_a_node_list = reduce(
        or_,
        (
            Q(access_list_id__in=model._default_manager.filter(graph=graph).values(slot.list_field))
            for model, slots in _MACHINE_SLOTS.items()
            for slot in slots
        ),
    )
    return set(
        NodeStorageAccessItem.objects.filter(in_a_node_list).values_list(
            "storage_file_id", flat=True
        )
    )


def _ceiling_for_request(request) -> MachineFileAccessCeiling:
    """The ceiling of the caller of `request`; without a request nobody holds anything."""
    if request is None:
        return _ceiling_holding_nothing(org_id=None)
    return MachineFileAccessCeiling(EntityPermissionResolver.for_request(request))


def _ceiling_for_user(user, org_id: int) -> MachineFileAccessCeiling:
    """The ceiling of `user` in `org_id`; no user, or one outside the organization, holds nothing."""
    if user is None:
        return _ceiling_holding_nothing(org_id)
    try:
        return MachineFileAccessCeiling(EntityPermissionResolver.for_user(user, org_id))
    except OrgMembershipRequiredError:
        return _ceiling_holding_nothing(org_id)


def _ceiling_holding_nothing(org_id: int | None) -> MachineFileAccessCeiling:
    nobody = EffectivePermissions(is_superadmin=False, role=None, by_resource={})
    return MachineFileAccessCeiling(EntityPermissionResolver(nobody, org_id))


def _rows_of(items: QuerySet) -> list[FileAccessRow]:
    """The rows of stored file access items, in one query."""
    return list(items.values_list(*_ROW_COLUMNS))


def _rows_of_data(items: Iterable[Mapping]) -> list[FileAccessRow]:
    """The rows of validated items: a `StorageFile` and its flags, an omitted flag unset."""
    return [
        (
            item["storage_file"].path,
            item["storage_file"].item_type,
            *(item.get(name, StorageAccess.UNSET) for name in _FLAG_NAMES),
        )
        for item in items
    ]


def _assert_fits(rows: list[FileAccessRow]) -> None:
    """Refuse a list being saved that does not fit one credential (`assert_list_fits`)."""
    # NOTE: imported here: the size check reaches the converter, which reaches the
    # surface serializers, which import this module.
    from tables.services.machine_file_access.size import assert_list_fits

    assert_list_fits(_compiler.compile(rows))


def _stored_list_rows(node: Model | None, list_field: str) -> list[FileAccessRow]:
    if node is None:
        return []
    list_id = getattr(node, f"{list_field}_id")
    if list_id is None:
        return []
    return _rows_of(NodeStorageAccessItem.objects.filter(access_list_id=list_id))


def _take_node_lists(
    ceiling: MachineFileAccessCeiling, model: type[Model], node: Model | None, validated_data: dict
) -> dict[str, list[dict]]:
    """Take a node's file access lists out of its serializer's data, after checking the save.

    Per machine of the node: the list being saved must fit one credential; a row added or
    widened needs the saver to hold its actions; changing what the code runs (its
    steering fields or nested code) needs every action the list, as saved, allows. Runs
    before anything is written.

    Args:
        node: The stored node, or None when the save creates it.
        validated_data: The serializer's data; each list field's value is taken out.

    Returns:
        The validated rows of each list the save carries, by list field.

    Raises:
        MachineFileAccessTooLargeError: A saved list does not fit one credential.
        MachineFileAccessDeniedError: The saver lacks an action the save needs.
    """
    slots = _MACHINE_SLOTS[model]
    incoming = {
        slot.list_field: validated_data.pop(slot.list_field)["storage_items"]
        for slot in slots
        if slot.list_field in validated_data
    }
    after_by_slot = {}
    for slot in slots:
        stored = _stored_list_rows(node, slot.list_field)
        items = incoming.get(slot.list_field)
        after = stored if items is None else _rows_of_data(items)
        if items is not None:
            _assert_fits(after)
        after_by_slot[slot] = (stored, after)
    for slot, (stored, after) in after_by_slot.items():
        if node is not None and _steering_changed(node, validated_data, slot):
            ceiling.assert_holds_all(after)
        else:
            ceiling.assert_may_set(before=stored, after=after)
    return incoming


def _prepare_node_lists(node: Model | None, validated_data: dict, incoming: Mapping) -> None:
    """Give the node a list for each one it is saved with and has none of yet, in `validated_data`.

    The node row then points at its list in the same save; rows are written afterwards
    (`_write_node_lists`), so the node's stored content hash is read before they change.
    """
    for list_field, items in incoming.items():
        has_list = node is not None and getattr(node, f"{list_field}_id") is not None
        if items and not has_list:
            validated_data[list_field] = NodeStorageAccessList.objects.create()


def _write_node_lists(node: Model, incoming: Mapping[str, list[dict]]) -> None:
    """Replace the rows of each of the node's lists that the save carries."""
    for list_field, items in incoming.items():
        list_id = getattr(node, f"{list_field}_id")
        if list_id is None:
            continue
        NodeStorageAccessItem.objects.filter(access_list_id=list_id).delete()
        NodeStorageAccessItem.objects.bulk_create(
            NodeStorageAccessItem(
                access_list_id=list_id,
                storage_file=item["storage_file"],
                **{name: item.get(name, StorageAccess.UNSET) for name in _FLAG_NAMES},
            )
            for item in items
        )


def _steering_changed(node: Model, validated_data: dict, slot: _MachineSlot) -> bool:
    for field_name in slot.steering_fields:
        if field_name in validated_data and getattr(node, field_name) != validated_data[field_name]:
            return True
    return any(
        field_name in validated_data
        and _python_code_changed(getattr(node, field_name), validated_data[field_name])
        for field_name in slot.code_fields
    )


def _python_code_changed(current, incoming) -> bool:
    """Whether the nested PythonCode data differs from the stored code in what it runs."""
    if current is None or incoming is None:
        return current is not incoming
    for field_name in PYTHON_CODE_STEERING_FIELDS:
        if field_name not in incoming:
            continue
        if field_name == "venv":
            if getattr(incoming["venv"], "pk", incoming["venv"]) != current.venv_id:
                return True
        elif incoming[field_name] != getattr(current, field_name):
            return True
    return False


def _assert_node_surfaces_may_be_set(
    ceiling: MachineFileAccessCeiling, model: type[Model], node: Model | None, validated_data: dict
) -> None:
    """Check a task or agent node's save against the rows its surfaces give its agent.

    The rows of every surface in the node's `surface_list` and of its own surface are
    compared as one set before and after the save: only rows added or widened need the
    saver's actions, so attaching a surface with rows the saver does not hold is refused
    and an unchanged node always saves. The node's own surface, when the save carries
    it, must fit one credential. Runs before anything is written.

    Raises:
        MachineFileAccessTooLargeError: The node's own surface does not fit one credential.
        MachineFileAccessDeniedError: The saver lacks an action a new or wider row needs.
    """
    if "surface_list" not in validated_data and "inline_surface" not in validated_data:
        return
    item_model, node_path = _INLINE_SURFACE_ROWS[model]
    stored_surface_ids = (
        set() if node is None else set(node.surface_list.values_list("pk", flat=True))
    )
    stored_inline_rows = (
        [] if node is None else _rows_of(item_model.objects.filter(**{node_path: node}))
    )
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
    surface_rows = _surface_rows(stored_surface_ids | surface_ids)
    ceiling.assert_may_set(
        before=[*_rows_in(surface_rows, stored_surface_ids), *stored_inline_rows],
        after=[*_rows_in(surface_rows, surface_ids), *inline_rows],
    )


def _surface_rows(surface_ids: set[int]) -> dict[int, list[FileAccessRow]]:
    """The rows of each of these surfaces, by surface id, in one query."""
    if not surface_ids:
        return {}
    rows: dict[int, list[FileAccessRow]] = {}
    for surface_id, *row in SurfaceStorageItem.objects.filter(
        surface_id__in=surface_ids
    ).values_list("surface_id", *_ROW_COLUMNS):
        rows.setdefault(surface_id, []).append(tuple(row))
    return rows


def _rows_in(rows_by_surface: Mapping[int, list[FileAccessRow]], surface_ids: Iterable[int]):
    return [row for surface_id in surface_ids for row in rows_by_surface.get(surface_id, ())]


def _assert_surface_rows_may_be_set(
    ceiling: MachineFileAccessCeiling, surface: Model | None, validated_data: dict
) -> None:
    """Check a surface save against its own rows: each agent using it gets them.

    A save that leaves the rows out changes nothing and is not checked. Runs before
    anything is written.

    Raises:
        MachineFileAccessTooLargeError: The rows do not fit one credential.
        MachineFileAccessDeniedError: The saver lacks an action a new or wider row needs.
    """
    if "storage_items" not in validated_data:
        return
    after = _rows_of_data(validated_data["storage_items"])
    _assert_fits(after)
    before = [] if surface is None else _rows_of(SurfaceStorageItem.objects.filter(surface=surface))
    ceiling.assert_may_set(before=before, after=after)


def _assert_agent_default_surfaces_may_be_set(
    ceiling: MachineFileAccessCeiling, agent: Model | None, items: list[Mapping]
) -> None:
    """Check setting an agent's default surfaces against the rows they give it (realtime).

    The rows of the agent's default surfaces and of the surfaces it owns are compared as
    one set before and after, as a node save compares its surfaces: only rows added or
    widened need the saver's actions. Every default surface counts, whatever its place:
    a place never widens what a surface gives. Runs before anything is written.

    Raises:
        MachineFileAccessDeniedError: The saver lacks an action a new or wider row needs.
    """
    owned_ids = set() if agent is None else set(agent.owned_surfaces.values_list("pk", flat=True))
    stored_ids = (
        set()
        if agent is None
        else set(
            AgentDefaultSurface.objects.filter(agent_definition=agent).values_list(
                "surface_id", flat=True
            )
        )
    )
    before_ids = stored_ids | owned_ids
    after_ids = {item["surface"].pk for item in items} | owned_ids
    surface_rows = _surface_rows(before_ids | after_ids)
    ceiling.assert_may_set(
        before=_rows_in(surface_rows, before_ids), after=_rows_in(surface_rows, after_ids)
    )


class _FileAccessCopy:
    """The file access one copy carries over: only what the copier may hand out.

    One per copy, handed to everything the copy creates. Each machine the copy creates
    keeps the flags the copier holds and loses the others (`held_subset`); what it lost
    is collected in `dropped`, which the copy returns so its response can warn about it.
    A surface the copy attaches anew must give nothing the copier lacks, or the copy is
    refused: a shared surface cannot lose rows for one attachment.
    """

    def __init__(self, ceiling: MachineFileAccessCeiling):
        self._ceiling = ceiling
        self.dropped: list[DroppedFileAccess] = []
        self._refusal_by_surface: dict[int, MachineFileAccessDeniedError | None] = {}

    @classmethod
    def for_user(cls, user, org_id: int) -> "_FileAccessCopy":
        """The copy made by `user` in `org_id`; no user holds nothing (`_ceiling_for_user`)."""
        return cls(_ceiling_for_user(user, org_id))

    def rows_of(self, items: Iterable[Model]) -> list[tuple[int, FileAccessRow]]:
        """Return the rows of stored file access items to copy, each with its file's id.

        `items` have their `storage_file` loaded. A flag the copier does not hold is
        left unset and recorded in `dropped`; a row left with nothing is not copied.
        """
        items = list(items)
        file_ids = {item.storage_file.path: item.storage_file_id for item in items}
        kept, dropped = self._ceiling.held_subset(
            (
                item.storage_file.path,
                item.storage_file.item_type,
                *(getattr(item, name) for name in _FLAG_NAMES),
            )
            for item in items
        )
        self.dropped.extend(dropped)
        return [(file_ids[row[0]], row) for row in kept]

    def node_list(
        self, source: NodeStorageAccessList | None, org_id: int
    ) -> NodeStorageAccessList | None:
        """A new list with the rows of `source` the copier may hand out; None when none is left.

        A row of a file outside `org_id` is never copied.
        """
        if source is None:
            return None
        copied = self.rows_of(
            source.storage_items.filter(storage_file__org_id=org_id).select_related("storage_file")
        )
        if not copied:
            return None
        access_list = NodeStorageAccessList.objects.create()
        NodeStorageAccessItem.objects.bulk_create(
            NodeStorageAccessItem(
                access_list=access_list,
                storage_file_id=file_id,
                **dict(zip(_FLAG_NAMES, flags, strict=True)),
            )
            for file_id, (_, _, *flags) in copied
        )
        return access_list

    def assert_may_attach(self, surfaces: Iterable[Model]) -> None:
        """Require the copier to hold every file action the surfaces give, before a copy attaches them.

        Each surface is judged once per copy, in one query for the ones not judged yet.

        Raises:
            _AttachedSurfacesCopyDeniedError: A surface gives an action the copier lacks;
                names every such surface.
        """
        surfaces = list(surfaces)
        unjudged = {surface.pk for surface in surfaces} - self._refusal_by_surface.keys()
        rows_by_surface = _surface_rows(unjudged)
        for surface_id in unjudged:
            self._refusal_by_surface[surface_id] = self._ceiling._refusal(
                before=(), after=rows_by_surface.get(surface_id, [])
            )
        refused = [
            surface for surface in surfaces if self._refusal_by_surface[surface.pk] is not None
        ]
        if refused:
            raise _AttachedSurfacesCopyDeniedError(
                surface_names=[surface.name for surface in refused],
                refusals=[self._refusal_by_surface[surface.pk] for surface in refused],
            )
