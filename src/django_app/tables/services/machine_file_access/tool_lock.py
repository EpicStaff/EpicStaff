"""What changing what python code executes requires (spec 8.2): a tool's code, a venv's libraries
and a custom library's versions.

A python tool that uses storage runs with the file rows of every machine it is allowed
in: an agent or task node, through the catalog surfaces it lists and its own surface, and
an agent's realtime chat, through its default and owned surfaces. Changing what the tool
executes therefore needs every file action those rows allow, and so does changing what
the model is told about the tool (its name, description and arguments), with or without
storage. Code in a virtual environment runs with its libraries, so they are locked by
the rows of every code that runs there: code node slots, with the rows of Flow files they
pick, and python tools. A venv still to be built installs whatever versions of a custom
library it allows, so those versions are locked by the same rows.
"""

from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from typing import NamedTuple

from agents.models.agent_models import AgentDefaultSurface, AgentDefinition
from agents.models.surface_models import Surface, SurfacePythonTool, ToolMode
from django.db.models import Model, Q, QuerySet
from src.shared.models import variables_to_args_schema
from tables.models import PythonCodeTool
from tables.models.python_models import normalize_tool_variables, tool_user_input_defaults
from tables.services.machine_file_access.ceiling import MachineFileAccessCeiling
from tables.services.machine_file_access.compiler import FileAccessRow
from tables.services.machine_file_access.default_surfaces import _reaching
from tables.services.machine_file_access.errors import (
    MachineFileAccessDeniedError,
    NodeLockedError,
    _RunsWithFileAccessDeniedError,
)
from tables.services.machine_file_access.flow_files import FLOW_FILE_ROW_COLUMNS, slot_running
from tables.services.machine_file_access.node_lock import told_rows_of_surface_machines
from tables.services.machine_file_access.rows import (
    _INLINE_SURFACE_ROWS,
    _INLINE_TOOL_CONNECTIONS,
    _ROW_COLUMNS,
    _rows_in,
    _surface_rows,
)
from tables.services.secrets.python_code_sites import GRAPH_PYTHON_CODE_SITES
from tables.services.secrets.secret_use_checks import installed_libraries

# What a nested PythonCode changes about the run: its source, its entrypoint, the arguments
# it is called with and the environment it runs in (which is where its libraries come from).
PYTHON_CODE_STEERING_FIELDS: tuple[str, ...] = ("code", "entrypoint", "global_kwargs", "venv")

# What the model is told about a tool, whether or not it uses storage: its name, its
# description, and its variables, whose agent inputs are the arguments it is called with.
# The model decides from them how to call the tool with what it read.
TOOL_FIELDS_THE_MODEL_IS_TOLD: tuple[str, ...] = ("name", "description", "variables")

_VENV_LIBRARIES_LOCKED = (
    "Code that runs in this virtual environment has file access you don't have. "
    "You can rename it, but not change its libraries."
)
_CUSTOM_LIBRARY_VERSIONS_LOCKED = (
    "Code that runs in a virtual environment still to install this library has file "
    "access you don't have. You can't add or delete its versions."
)


class _ToolReach(NamedTuple):
    """The machines tools are allowed in (`PythonToolCodeLock._machines_reached_by_tools`).

    Attributes:
        machines_by_tool: The machines of each tool, by tool id.
        machines: Each machine's surfaces and own surface rows (none for a realtime
            chat), by machine.
        rows_by_surface: The rows of every such surface, binned ones included.
    """

    machines_by_tool: dict[int, set[Hashable]]
    machines: dict[Hashable, tuple[set[int], list[FileAccessRow]]]
    rows_by_surface: dict[int, list[FileAccessRow]]

    def rows_by_machine(self, tool_ids: Iterable[int]) -> dict[Hashable, list[FileAccessRow]]:
        """Every row of each machine one of these tools is allowed in, by machine."""
        return {
            key: _machine_rows(self.machines[key], self.rows_by_surface)
            for tool_id in tool_ids
            for key in self.machines_by_tool.get(tool_id, ())
        }


class ToolLockReasons(NamedTuple):
    """Why the saver may not change parts of a python tool; None for a part they may change.

    Attributes:
        code: What the tool runs (`PythonToolCodeLock.assert_may_change_tool_code`).
        model_facing_fields: `TOOL_FIELDS_THE_MODEL_IS_TOLD`.
    """

    code: str | None
    model_facing_fields: str | None


class PythonToolCodeLock:
    """Who may change what a python tool or a virtual environment's code executes.

    The saver must hold every file action of every row the code runs with, under the
    delegation ceiling; rows of agents and files the saver cannot view count all the
    same and are never named. Machines in the recycle bin count too: a restore brings
    them back, to run the changed code with their rows.
    """

    def __init__(self, ceiling: MachineFileAccessCeiling):
        self._ceiling = ceiling

    def rows_reached_by_tool(
        self, tool_ids: Iterable[int], org_id: int | None
    ) -> dict[int, list[FileAccessRow]]:
        """Return the rows each tool runs with wherever it is allowed in `org_id`, by tool id.

        A tool reaches a machine through a connection in allow mode on one of its
        surfaces; a connection in deny mode reaches nothing, and a tool connected several
        times reaches each machine once. A machine's rows are all of its surfaces' rows,
        as the run combines them. Whether the tool uses storage is not asked. A fixed
        number of queries, whatever the number of tools and machines; a tool reaching no
        row has no entry.
        """
        reach = self._machines_reached_by_tools(tool_ids, org_id)
        reached = {}
        for tool_id in reach.machines_by_tool:
            rows = [row for rows in reach.rows_by_machine([tool_id]).values() for row in rows]
            if rows:
                reached[tool_id] = list(dict.fromkeys(rows))
        return reached

    def _machines_reached_by_tools(self, tool_ids: Iterable[int], org_id: int | None) -> _ToolReach:
        """The machines each tool is allowed in, as `rows_reached_by_tool` finds them."""
        tool_ids = set(tool_ids)
        if not tool_ids:
            return _ToolReach({}, {}, {})
        allowed = Q(python_tool_id__in=tool_ids, mode=ToolMode.ALLOW)
        catalog_surfaces_by_tool = _grouped(
            SurfacePythonTool.all_objects.filter(allowed, surface__org_id=org_id).values_list(
                "python_tool_id", "surface_id"
            )
        )
        catalog_surface_ids = set().union(*catalog_surfaces_by_tool.values())

        machines_by_tool: dict[int, set[Hashable]] = {}
        machines: dict[Hashable, tuple[set[int], list[FileAccessRow]]] = {}
        for model, connection_model in _INLINE_TOOL_CONNECTIONS.items():
            _, node_path = _INLINE_SURFACE_ROWS[model]
            nodes = model.all_objects.filter(graph__org_id=org_id)
            inline_nodes_by_tool = _grouped(
                connection_model.all_objects.filter(
                    allowed, **{f"{node_path}__in": nodes}
                ).values_list("python_tool_id", node_path)
            )
            reached_nodes = nodes.filter(
                Q(surface_list__in=catalog_surface_ids)
                | Q(pk__in=set().union(*inline_nodes_by_tool.values()))
            )
            for machine, (surface_ids, own_rows) in node_machines(model, reached_nodes).items():
                _, node_id = machine
                machines[machine] = (surface_ids, own_rows)
                for tool_id in tool_ids:
                    if surface_ids & catalog_surfaces_by_tool.get(
                        tool_id, set()
                    ) or node_id in inline_nodes_by_tool.get(tool_id, ()):
                        machines_by_tool.setdefault(tool_id, set()).add(machine)

        for agent_id, surface_ids in _realtime_surfaces_of_agents_using(
            catalog_surface_ids, org_id
        ).items():
            machine = (AgentDefinition, agent_id)
            machines[machine] = (surface_ids, [])
            for tool_id in tool_ids:
                if surface_ids & catalog_surfaces_by_tool.get(tool_id, set()):
                    machines_by_tool.setdefault(tool_id, set()).add(machine)

        rows_by_surface = _surface_rows(
            set().union(*(surface_ids for surface_ids, _ in machines.values())),
            include_binned=True,
        )
        return _ToolReach(machines_by_tool, machines, rows_by_surface)

    def rows_reached_by_venv(
        self, binding_ids: Iterable[int], org_id: int
    ) -> dict[int, list[FileAccessRow]]:
        """Return the rows of every code that runs in each virtual environment, by binding id.

        The code node slots set to it (`GRAPH_PYTHON_CODE_SITES`) bring the rows of their
        flow's Flow files they pick, as the slot gets them; the python tools whose code
        runs in it and that use storage bring the rows they reach
        (`rows_reached_by_tool`). A fixed number of queries, whatever the number of venvs;
        a venv reaching no row has no entry.
        """
        binding_ids = set(binding_ids)
        picked_rows_by_venv, tools_by_venv, reach = self._code_in_venvs(binding_ids, org_id)
        reached = {}
        for binding_id in binding_ids:
            rows = _venv_rows(binding_id, picked_rows_by_venv, tools_by_venv, reach)
            if rows:
                reached[binding_id] = list(dict.fromkeys(rows))
        return reached

    def _code_in_venvs(
        self, binding_ids: set[int], org_id: int
    ) -> tuple[dict[int, list[FileAccessRow]], dict[int, set[int]], _ToolReach]:
        """What runs in each of these virtual environments, as `rows_reached_by_venv` reads it.

        Returns:
            The rows the code node slots set to each venv pick, by binding id; the tools
            using storage whose code runs in each, by binding id; and the machines those
            tools are allowed in.
        """
        if not binding_ids:
            return {}, {}, _ToolReach({}, {}, {})
        picked_rows_by_venv: dict[int, list[FileAccessRow]] = {}
        for site in GRAPH_PYTHON_CODE_SITES:
            slot = slot_running(site.model, site.code_field)
            venv_column = f"{site.code_field}__venv"
            picks = site.model.all_objects.filter(
                graph__org_id=org_id,
                **{f"{venv_column}__in": binding_ids, f"{slot.pick_field}__isnull": False},
            ).values_list(
                venv_column, *(f"{slot.pick_field}__{column}" for column in FLOW_FILE_ROW_COLUMNS)
            )
            for venv_id, *columns in picks:
                picked_rows_by_venv.setdefault(venv_id, []).append(slot.access_row(*columns))
        tools_by_venv = _grouped(
            PythonCodeTool.all_objects.filter(
                python_code__venv__in=binding_ids, use_storage=True
            ).values_list("python_code__venv", "pk")
        )
        reach = self._machines_reached_by_tools(set().union(*tools_by_venv.values()), org_id)
        return picked_rows_by_venv, tools_by_venv, reach

    def assert_may_change_tool_code(self, tool: PythonCodeTool, validated_data: dict) -> None:
        """Require the saver to hold every file action the tool runs with, when the save changes what it runs or what the model is told about it.

        What it runs: `_save_changes_what_tool_runs`. What the model is told:
        `TOOL_FIELDS_THE_MODEL_IS_TOLD`, for a tool with or without storage, judged on the
        same machines and rows. A save changing neither, new labels for one, or sending
        the stored values, needs nothing and reads nothing. Runs before anything is
        written.

        Args:
            tool: The stored tool.
            validated_data: The tool serializer's data for the save.

        Raises:
            MachineFileAccessDeniedError: The saver lacks an action of a row the tool
                reaches; the message names the tool only, the body the files as every
                ceiling refusal does.
        """
        if not (
            _save_changes_what_tool_runs(tool, validated_data)
            or _save_changes_what_the_model_is_told(tool, validated_data)
        ):
            return
        refusal = self._refusal_of_changing(tool)
        if refusal is not None:
            raise _RunsWithFileAccessDeniedError(
                refusal=refusal, message=_tool_locked(tool)
            ) from refusal

    def lock_reason(self, tool: PythonCodeTool) -> str | None:
        """Return why the saver may not change what the tool runs, or None when they may."""
        return self.lock_reasons(tool).code

    def lock_reasons(self, tool: PythonCodeTool) -> ToolLockReasons:
        """Return why the saver may not change the tool's code or what the model is told about it.

        One read of the tool's reach, judged on the same rows as the save
        (`assert_may_change_tool_code`); the text names the tool only. The code reason is
        None for a tool that does not use storage: its code runs with no file. Turning
        storage on is still checked on save.
        """
        rows = self.rows_reached_by_tool([tool.pk], tool.org_id).get(tool.pk, [])
        reason = _tool_locked(tool) if self._ceiling.keys_refused({tool.pk: rows}) else None
        return ToolLockReasons(
            code=reason if tool.use_storage else None, model_facing_fields=reason
        )

    def _refusal_of_changing(self, tool: PythonCodeTool) -> MachineFileAccessDeniedError | None:
        """The refusal of every row the tool runs with, or None when the saver holds them all."""
        reach = self._machines_reached_by_tools([tool.pk], tool.org_id)
        return self._refusal_of_running_with(reach, reach.rows_by_machine([tool.pk]))

    def _refusal_of_running_with(
        self,
        reach: _ToolReach,
        rows_by_machine: Mapping[Hashable, list[FileAccessRow]],
        picked_rows: Sequence[FileAccessRow] = (),
    ) -> MachineFileAccessDeniedError | None:
        """The refusal of the rows code runs with, or None when the saver holds them all.

        Judged on every row: the rows of each machine a tool is allowed in, and the rows
        code node slots pick. Told only through the surfaces the saver is shown
        (`told_rows_of_surface_machines`), a realtime chat's included; a picked row is
        told as the node lock tells it.

        Args:
            rows_by_machine: The rows of each machine of `reach` the code runs in.
            picked_rows: The rows code node slots pick.
        """
        machines = {key: reach.machines[key] for key in rows_by_machine}
        rows = [*picked_rows, *(row for rows in rows_by_machine.values() for row in rows)]
        try:
            self._ceiling.assert_may_change_node(
                list(dict.fromkeys(rows)),
                told_rows=lambda: [
                    *picked_rows,
                    *told_rows_of_surface_machines(
                        self._ceiling.shown_surfaces(),
                        machines,
                        reach.rows_by_surface,
                        rows_by_machine,
                    ),
                ],
            )
        except NodeLockedError as refusal:
            return refusal
        return None

    def _libs_lock_reasons(self, binding_ids: Iterable[int], org_id: int) -> dict[int, str]:
        """Why the saver may not change each venv's libraries, by binding id; a free venv has no entry.

        A fixed number of queries, whatever the number of venvs.
        """
        refused = self._ceiling.keys_refused(self.rows_reached_by_venv(binding_ids, org_id))
        return dict.fromkeys(refused, _VENV_LIBRARIES_LOCKED)

    def _assert_may_change_venv_libraries(
        self, binding: Model, data: dict, *, read_current_libs: Callable[[], list]
    ) -> None:
        """Refuse a change of a venv's libraries unless the saver holds every row code in it runs with.

        Only the libraries are locked: a write leaving them as they are, a rename for
        one, needs nothing. The current libraries live in the sandbox, so
        `read_current_libs` is called only for a venv code with rows runs in.

        Raises:
            MachineFileAccessDeniedError: The libraries change and the saver lacks an
                action of a row.
        """
        if "libs" not in data:
            return
        picked_rows_by_venv, tools_by_venv, reach = self._code_in_venvs(
            {binding.pk}, binding.org_id
        )
        if not _venv_rows(binding.pk, picked_rows_by_venv, tools_by_venv, reach):
            return
        if installed_libraries(read_current_libs()) == installed_libraries(data["libs"]):
            return
        refusal = self._refusal_of_running_with(
            reach,
            reach.rows_by_machine(tools_by_venv.get(binding.pk, ())),
            picked_rows_by_venv.get(binding.pk, []),
        )
        if refusal is not None:
            raise _RunsWithFileAccessDeniedError(
                refusal=refusal, message=_VENV_LIBRARIES_LOCKED
            ) from refusal

    def _assert_may_change_custom_library_versions(
        self,
        venv_ids: Iterable[int],
        org_id: int,
        *,
        read_venvs_taking_any_version: Callable[[Iterable[int]], Iterable[int]],
    ) -> None:
        """Refuse a new or deleted version of a custom library code with rows may still install.

        A venv's build installs whichever stored version its entry allows, and stamps that
        version onto the entry: once built, the venv keeps it (the sandbox refuses to delete
        a stamped version). An entry with no version yet, of a venv still to be built,
        takes whatever versions exist when the build runs, so the upload or delete decides
        what code waiting in that venv executes. `read_venvs_taking_any_version` answers,
        out of the venvs code with rows runs in, which ones hold such an entry for the
        library; it is called only when there is one.

        Raises:
            MachineFileAccessDeniedError: Such a venv exists and the saver lacks an action
                of a row of code running in it.
        """
        venv_ids = set(venv_ids)
        picked_rows_by_venv, tools_by_venv, reach = self._code_in_venvs(venv_ids, org_id)
        venvs_with_rows = {
            venv_id
            for venv_id in venv_ids
            if _venv_rows(venv_id, picked_rows_by_venv, tools_by_venv, reach)
        }
        if not venvs_with_rows:
            return
        taking_any_version = set(read_venvs_taking_any_version(venvs_with_rows))
        refusal = self._refusal_of_running_with(
            reach,
            reach.rows_by_machine(
                set().union(*(tools_by_venv.get(venv_id, set()) for venv_id in taking_any_version))
            ),
            [row for venv_id in taking_any_version for row in picked_rows_by_venv.get(venv_id, ())],
        )
        if refusal is not None:
            raise _RunsWithFileAccessDeniedError(
                refusal=refusal, message=_CUSTOM_LIBRARY_VERSIONS_LOCKED
            )


def _rows_of_machines_using_surface(
    surface: Model, rows: list[FileAccessRow]
) -> list[list[FileAccessRow]]:
    """The rows each machine using `surface` runs with once the surface holds `rows`.

    A machine uses it as a tool does (`PythonToolCodeLock.rows_reached_by_tool`): a task
    or agent node listing it, binned ones included, with all its surfaces' rows and its
    own; an agent whose realtime chat it reaches, with the rows of every surface reaching
    it. A fixed number of queries, whatever the number of machines.
    """
    machines: dict[Hashable, tuple[set[int], list[FileAccessRow]]] = {}
    for model in _INLINE_TOOL_CONNECTIONS:
        machines |= node_machines(
            model, model.all_objects.filter(graph__org_id=surface.org_id, surface_list=surface)
        )
    for agent_id, surface_ids in _realtime_surfaces_of_agents_using(
        {surface.pk}, surface.org_id
    ).items():
        machines[(AgentDefinition, agent_id)] = (surface_ids, [])
    rows_by_surface = _surface_rows(
        set().union(*(surface_ids for surface_ids, _ in machines.values())), include_binned=True
    )
    rows_by_surface[surface.pk] = rows
    return [
        [*_rows_in(rows_by_surface, surface_ids), *own_rows]
        for surface_ids, own_rows in machines.values()
    ]


def node_machines(
    model: type[Model], nodes: QuerySet
) -> dict[Hashable, tuple[set[int], list[FileAccessRow]]]:
    """Each of these task or agent nodes as a machine: the surfaces it lists and its own surface's rows.

    Keyed by (model, node id); binned surfaces and rows are counted, as a restore brings
    them back. Two queries.
    """
    item_model, node_path = _INLINE_SURFACE_ROWS[model]
    surfaces_by_node = _grouped(
        model.all_objects.filter(pk__in=nodes.values("pk")).values_list("pk", "surface_list")
    )
    own_rows_by_node = _rows_by_key(
        item_model.all_objects.filter(**{f"{node_path}__in": surfaces_by_node}).values_list(
            node_path, *_ROW_COLUMNS
        )
    )
    return {
        (model, node_id): (surface_ids, own_rows_by_node.get(node_id, []))
        for node_id, surface_ids in surfaces_by_node.items()
    }


def _save_changes_what_tool_runs(tool: PythonCodeTool, validated_data: dict) -> bool:
    """Whether a save of `tool` changes what it executes with files (spec 8.2).

    Its code, entrypoint, arguments or venv while it uses storage after the save, and
    turning storage on, which hands its code the rows of its machines. Name, description,
    labels and variables change nothing it executes; name, description and variables
    are what the model is told about it (`_save_changes_what_the_model_is_told`).
    """
    if not validated_data.get("use_storage", tool.use_storage):
        return False
    if not tool.use_storage:
        return True
    return "python_code" in validated_data and _python_code_changed(
        tool.python_code, validated_data["python_code"]
    )


def _save_changes_what_the_model_is_told(tool: PythonCodeTool, validated_data: dict) -> bool:
    """Whether a save of `tool` changes a value of `TOOL_FIELDS_THE_MODEL_IS_TOLD`.

    Its variables are compared as the run takes them (`_variables_as_run`), so a form
    that sends the stored variables back in another shape changes nothing.
    """
    for name in TOOL_FIELDS_THE_MODEL_IS_TOLD:
        if name not in validated_data:
            continue
        sent, stored = validated_data[name], getattr(tool, name)
        if name == "variables":
            sent, stored = _variables_as_run(sent), _variables_as_run(stored)
        if sent != stored:
            return True
    return False


def _variables_as_run(variables: object) -> tuple[dict, dict]:
    """What a run takes from a tool's variables: the arguments schema the model is told, and the user inputs' defaults its code gets."""
    declared = normalize_tool_variables(variables)
    return variables_to_args_schema(declared), tool_user_input_defaults(declared)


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


def _tool_locked(tool: PythonCodeTool) -> str:
    return f"Can't edit '{tool.name}': it runs with file access you don't have"


def _venv_rows(
    binding_id: int,
    picked_rows_by_venv: Mapping[int, list[FileAccessRow]],
    tools_by_venv: Mapping[int, set[int]],
    reach: _ToolReach,
) -> list[FileAccessRow]:
    """Every row code in one venv runs with (`PythonToolCodeLock._code_in_venvs`)."""
    return [
        *picked_rows_by_venv.get(binding_id, ()),
        *(
            row
            for rows in reach.rows_by_machine(tools_by_venv.get(binding_id, ())).values()
            for row in rows
        ),
    ]


def _machine_rows(
    machine: tuple[set[int], list[FileAccessRow]],
    rows_by_surface: Mapping[int, list[FileAccessRow]],
) -> list[FileAccessRow]:
    """Every row a machine runs with: its surfaces' rows and its own surface's."""
    surface_ids, own_rows = machine
    return [*_rows_in(rows_by_surface, surface_ids), *own_rows]


def _grouped(pairs: Iterable[tuple[Hashable, Hashable]]) -> dict[Hashable, set]:
    """The second values of the pairs by their first; a None second value only makes the key known."""
    grouped: dict[Hashable, set] = {}
    for key, value in pairs:
        values = grouped.setdefault(key, set())
        if value is not None:
            values.add(value)
    return grouped


def _rows_by_key(rows: Iterable[tuple]) -> dict[Hashable, list[FileAccessRow]]:
    """File access rows read with a leading key column, by that key."""
    grouped: dict[Hashable, list[FileAccessRow]] = {}
    for key, *row in rows:
        grouped.setdefault(key, []).append(tuple(row))
    return grouped


def _realtime_surfaces_of_agents_using(
    surface_ids: set[int], org_id: int | None
) -> dict[int, set[int]]:
    """The surfaces reaching the realtime chat of each agent such a surface reaches, by agent id.

    Two queries for every agent: their default-surface rows and their owned surfaces.
    """
    if not surface_ids:
        return {}
    candidates = AgentDefinition.all_objects.filter(org_id=org_id).filter(
        Q(default_surfaces__surface_id__in=surface_ids) | Q(owned_surfaces__in=surface_ids)
    )
    default_rows_by_agent: dict[int, list[tuple[int, str]]] = {}
    for agent_id, surface_id, place in AgentDefaultSurface.all_objects.filter(
        agent_definition__in=candidates.values("pk")
    ).values_list("agent_definition_id", "surface_id", "place"):
        default_rows_by_agent.setdefault(agent_id, []).append((surface_id, place))
    owned_by_agent = _grouped(
        Surface.all_objects.filter(owner_agent__in=candidates.values("pk")).values_list(
            "owner_agent_id", "pk"
        )
    )
    surfaces_by_agent = {}
    for agent_id in {*default_rows_by_agent, *owned_by_agent}:
        reaching = set(
            _reaching(default_rows_by_agent.get(agent_id, []), owned_by_agent.get(agent_id, ()))
        )
        if reaching & surface_ids:
            surfaces_by_agent[agent_id] = reaching
    return surfaces_by_agent
