"""The node lock beyond the node: what a locked node runs on and is configured through elsewhere.

An agent or task node runs with its agent definition's name, instructions, model choice
and limits, and with what each surface it lists gives it: instructions, tools and
knowledge. The agent is told the name and description of each MCP tool and knowledge
source its surfaces give it, and an MCP tool's transport says where its calls go. It
sends what it works on, file content included, to the LLM configs the definition runs
on: its own config or the organization's default agent config, and its fallback. A
Classification Decision Table node sends what its code read to the LLM configs its
prompts run on: a prompt's own config or its decision model config's, else the table's own
or the organization's default decision table config, and the table's fallback. Each
config calls its model by the model's name and provider.

Changing any of these changes what the node does with its file access, so it needs every
file action of every node that runs on it, as the node lock (`NodeFileAccessLock`) asks
of a change of the node itself: what an agent or task node gets in its flow, what a
decision table gets through the rows it picked. Nodes of flows in the recycle bin
count: a restore runs them with the change. Deleting any of these objects is not judged
here. An agent's realtime chat is no machine of this lock, and a knowledge source's
documents and search configs are not judged.
"""

from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager

from agents.models.agent_models import AgentDefinition
from agents.models.surface_models import SURFACE_CONTENT_PREFETCHES, Surface, ToolMode
from ai_models.default_model_config import DefaultModelRole
from ai_models.models import DefaultModels, LLMConfig, LLMModel
from django.db.models import Model, Q, QuerySet, prefetch_related_objects
from rbac.authorship.last_edit import (
    comparable_state,
    reload_persisted_state,
    state_serializer_for,
)
from rest_framework import serializers
from tables.models.graph_models import ClassificationDecisionTableNode
from tables.services.machine_file_access.ceiling import MachineFileAccessCeiling
from tables.services.machine_file_access.errors import (
    NodeLockedError,
    _RunsWithFileAccessDeniedError,
)
from tables.services.machine_file_access.file_access_entries import FileAccessRow
from tables.services.machine_file_access.file_access_resolution import (
    ResolvedAccess,
    intersect,
    resolve_list,
    resolve_surfaces,
)
from tables.services.machine_file_access.flow_files import (
    NodeFileAccessSlot,
    flow_rows_with_binned,
    picks_with_binned,
)
from tables.services.machine_file_access.node_lock import told_access_of_surface_machines
from tables.services.machine_file_access.rows import _INLINE_SURFACE_ROWS, _surface_rows
from tables.services.machine_file_access.tool_lock import node_machines

# What a save may change on an agent definition that a node locked for the saver runs on:
# its description, its client data (metadata), its labels, and its default surfaces, which
# reach its realtime chat and are judged there (`_assert_agent_default_surfaces_may_be_set`).
# Its name is locked: the agent's prompt carries it. Every other field the save sends is
# locked, so a field added later is locked without anyone listing it.
AGENT_DEFINITION_FIELDS_FREE_OF_THE_LOCK = frozenset(
    {"description", "metadata", "labels", "default_surfaces"}
)

# What a save may change on a stored surface that a node locked for the saver lists: its
# name and its labels, which no run reads. Its file rows and its owner agent are judged by
# the surface's own checks (`_assert_surface_rows_may_be_set`). Everything else the surface
# renders is locked: its instructions, python and MCP tools, knowledge, and a field added
# later.
SURFACE_FIELDS_FREE_OF_THE_LOCK = frozenset({"name", "labels"})
_SURFACE_FIELDS_JUDGED_ELSEWHERE = frozenset({"storage_items", "owner_agent"})

# What a save may change on an LLM config that a node locked for the saver runs on: its
# name, its visibility in pickers, its tags, and its context window, which only knowledge
# search reads. Every other field is locked, as above.
LLM_CONFIG_FIELDS_FREE_OF_THE_LOCK = frozenset(
    {"custom_name", "is_visible", "tags", "context_window"}
)

# The fields of a model that say where a config on it sends content: LiteLLM routes a
# request by the model's name (a vendor prefix, or a URL) and its provider.
LLM_MODEL_ROUTING_FIELDS = ("name", "llm_provider")

# What a save may change on an MCP tool a locked node's surface allows: its labels, which
# no run reads. Its transport, tool name, name, secret and timeouts reach the run, and so
# does a field added later.
MCP_TOOL_FIELDS_FREE_OF_THE_LOCK = frozenset({"labels"})

# What a save may change on a decision model config a locked decision table's prompt runs
# on: its name. Its provider, model, connection, secret and LLM config reach the run, and so
# does a field added later.
DECISION_CONFIG_FIELDS_FREE_OF_THE_LOCK = frozenset({"custom_name"})

# The organization defaults a node runs on, while it uses the default.
_DEFAULTS_NODES_RUN_ON = frozenset(
    {DefaultModelRole.AGENT, DefaultModelRole.CLASSIFICATION_DECISION_TABLE}
)

_AGENT_LOCKED = (
    "You can't change what this agent runs: a node that uses it has file access "
    "your role doesn't have."
)
_SURFACE_LOCKED = (
    "You can't change what this surface gives: a node that uses it has file access "
    "your role doesn't have."
)
_KNOWLEDGE_SOURCE_LOCKED = (
    "You can't change what the agent is told about this knowledge source: a node that "
    "uses it has file access your role doesn't have."
)
_MCP_TOOL_LOCKED = (
    "You can't change where this MCP tool sends content: a node that uses it has file "
    "access your role doesn't have."
)
_DECISION_CONFIG_LOCKED = (
    "You can't change where this decision model config sends content: a node that runs on "
    "it has file access your role doesn't have."
)
_LLM_CONFIG_LOCKED = (
    "You can't change where this LLM config sends content: a node that runs on it has "
    "file access your role doesn't have."
)
_LLM_MODEL_LOCKED = (
    "You can't change where this model sends content: a node that runs on it has file "
    "access your role doesn't have."
)
_DEFAULT_CONFIG_LOCKED = (
    "You can't change this default model: a node that runs on it has file access "
    "your role doesn't have."
)

_NodeKey = tuple[type[Model], int]


class NodeRunInputLock:
    """May this person change something a locked node's run takes in?

    The saver must hold every file action of every node that runs on what the save
    changes, under the delegation ceiling. The refusal is the node lock's
    (`MachineFileAccessCeiling.assert_may_change_node`): it names files only from the
    surfaces the saver is shown, and never the node or its flow.

    Each check runs inside the save's transaction, after the organization's checked-save
    lock (`lock_org_checked_saves`) and before the save commits.
    """

    def __init__(self, ceiling: MachineFileAccessCeiling):
        self._ceiling = ceiling

    def assert_may_change_agent(self, agent_definition: AgentDefinition, data: Mapping) -> None:
        """Refuse a save that changes what the agent runs, unless the saver holds the access of every node using it.

        A field of `AGENT_DEFINITION_FIELDS_FREE_OF_THE_LOCK`, and a value sent as it is
        stored, change nothing and read nothing. Runs before anything is written.

        Raises:
            MachineFileAccessDeniedError: The save changes a locked field and a node using
                the agent has a file action the saver may not hand out.
        """
        if not _changes_a_locked_field(
            agent_definition, data, AGENT_DEFINITION_FIELDS_FREE_OF_THE_LOCK
        ):
            return
        self._assert_holds_access_of_nodes(
            _nodes_of_agents(AgentDefinition.all_objects.filter(pk=agent_definition.pk)),
            agent_definition.org_id,
            _AGENT_LOCKED,
        )

    @contextmanager
    def guarding_surface(
        self, serializer: serializers.BaseSerializer, surface: Surface
    ) -> Iterator[None]:
        """Guard a save of a stored surface by `serializer`, which writes it inside this block.

        When the save sends a field other than `SURFACE_FIELDS_FREE_OF_THE_LOCK` and the
        fields judged elsewhere, and an agent or task node lists the surface, it is
        rendered now and again after the block, without those fields; a difference needs
        the access of every such node. Enter it inside the save's transaction, after the
        surface is locked and re-read. A save of free fields reads nothing; a surface no
        node lists costs one query per node model.

        Raises:
            MachineFileAccessDeniedError: The save changed what the surface gives and a
                node listing it has a file action the saver may not hand out.
        """
        not_free = (
            serializer.validated_data.keys()
            - SURFACE_FIELDS_FREE_OF_THE_LOCK
            - _SURFACE_FIELDS_JUDGED_ELSEWHERE
        )
        nodes = {model: Q(surface_list=surface) for model in _INLINE_SURFACE_ROWS}
        graph_by_node = _graph_by_node(nodes, surface.org_id) if not_free else {}
        if not graph_by_node:
            yield
            return
        state_serializer = state_serializer_for(serializer)
        before = _surface_state(state_serializer, surface)
        yield
        reload_persisted_state(surface)
        if _surface_state(state_serializer, surface) != before:
            self._assert_holds_access_of(graph_by_node, _SURFACE_LOCKED)

    def assert_may_change_knowledge_source(self, collection: Model, data: Mapping) -> None:
        """Refuse a new name or description of a knowledge source, unless the saver holds the access of every node using it.

        The agent is told them as the knowledge tool's name and description. A node uses
        the source through a surface it lists, or its own surface, whose knowledge has it.
        Every field the update takes is locked; a value sent as stored changes nothing.
        Its documents and search configs are not judged here.

        Raises:
            MachineFileAccessDeniedError: The save changes a field and a node using the
                source has a file action the saver may not hand out.
        """
        if not _changes_a_locked_field(collection, data, frozenset()):
            return
        self._assert_holds_access_of_nodes(
            _nodes_with_surface_items("knowledge", collection=collection),
            collection.org_id,
            _KNOWLEDGE_SOURCE_LOCKED,
        )

    def assert_may_change_mcp_tool(self, tool: Model, data: Mapping) -> None:
        """Refuse a save that changes how an MCP tool is reached or called, unless the saver holds the access of every node allowing it.

        A node allows the tool through a surface it lists, or its own surface, that
        connects it in allow mode. A field of `MCP_TOOL_FIELDS_FREE_OF_THE_LOCK`, and a
        value sent as stored, change nothing.

        Raises:
            MachineFileAccessDeniedError: The save changes a locked field and a node
                allowing the tool has a file action the saver may not hand out.
        """
        if not _changes_a_locked_field(tool, data, MCP_TOOL_FIELDS_FREE_OF_THE_LOCK):
            return
        self._assert_holds_access_of_nodes(
            _nodes_with_surface_items("mcp_tools", mcp_tool=tool, mode=ToolMode.ALLOW),
            tool.org_id,
            _MCP_TOOL_LOCKED,
        )

    def assert_may_change_decision_config(self, config: Model, data: Mapping) -> None:
        """Refuse a save that changes where a decision model config sends content, unless the saver holds the access of every decision table running on it.

        A decision table runs on it through a prompt that uses it. A field of
        `DECISION_CONFIG_FIELDS_FREE_OF_THE_LOCK`, and a value sent as stored, change
        nothing.

        Raises:
            MachineFileAccessDeniedError: The save changes a locked field and a decision
                table running on the config has a file action the saver may not hand out.
        """
        if not _changes_a_locked_field(config, data, DECISION_CONFIG_FIELDS_FREE_OF_THE_LOCK):
            return
        self._assert_holds_access_of_nodes(
            {ClassificationDecisionTableNode: Q(prompt_configs__decision_config=config)},
            config.org_id,
            _DECISION_CONFIG_LOCKED,
        )

    def assert_may_change_llm_config(self, config: LLMConfig, data: Mapping) -> None:
        """Refuse a save that changes how the config calls its model, unless the saver holds the access of every node running on it.

        A field of `LLM_CONFIG_FIELDS_FREE_OF_THE_LOCK`, and a value sent as it is stored,
        change nothing and read nothing. Runs before anything is written.

        Raises:
            MachineFileAccessDeniedError: The save changes a locked field and a node
                running on the config has a file action the saver may not hand out.
        """
        if not _changes_a_locked_field(config, data, LLM_CONFIG_FIELDS_FREE_OF_THE_LOCK):
            return
        self._assert_holds_access_of_nodes(
            _nodes_running_on_configs("", config), config.org_id, _LLM_CONFIG_LOCKED
        )

    def assert_may_change_llm_model(self, model: LLMModel, data: Mapping) -> None:
        """Refuse a rename or a provider move of a model, unless the saver holds the access of every node running on it.

        A node runs on the model through a config it runs on that uses the model. Only
        `LLM_MODEL_ROUTING_FIELDS` are judged, and only a value other than the stored one.
        Runs before anything is written.

        Raises:
            MachineFileAccessDeniedError: The save changes where the model sends content
                and a node running on it has a file action the saver may not hand out.
        """
        routing = {name: data[name] for name in LLM_MODEL_ROUTING_FIELDS if name in data}
        if not _changes_a_locked_field(model, routing, frozenset()):
            return
        self._assert_holds_access_of_nodes(
            _nodes_running_on_configs("__model", model), model.org_id, _LLM_MODEL_LOCKED
        )

    def assert_may_change_org_defaults(
        self, org_id: int, roles: Iterable[DefaultModelRole]
    ) -> None:
        """Refuse a new default of these roles, unless the saver holds the access of every node using one of them.

        Call it with the roles whose config a save changes; only the agent and the
        decision table defaults are run by nodes. Runs before anything is written.

        Raises:
            MachineFileAccessDeniedError: A node that uses a changed default has a file
                action the saver may not hand out.
        """
        roles = set(roles) & _DEFAULTS_NODES_RUN_ON
        nodes: dict[type[Model], Q] = {}
        if DefaultModelRole.AGENT in roles:
            nodes |= _nodes_of_agents(
                AgentDefinition.all_objects.filter(org_id=org_id, use_default_llm_config=True)
            )
        if DefaultModelRole.CLASSIFICATION_DECISION_TABLE in roles:
            nodes[ClassificationDecisionTableNode] = Q(use_default_llm_config=True)
        if nodes:
            self._assert_holds_access_of_nodes(nodes, org_id, _DEFAULT_CONFIG_LOCKED)

    def _assert_holds_access_of_nodes(
        self, nodes: Mapping[type[Model], Q], org_id: int | None, message: str
    ) -> None:
        """Refuse unless the saver holds every file action of the nodes of `org_id` matching `nodes`, by model.

        One query per node model when no node matches.
        """
        graph_by_node = _graph_by_node(nodes, org_id)
        if graph_by_node:
            self._assert_holds_access_of(graph_by_node, message)

    def _assert_holds_access_of(self, graph_by_node: Mapping[_NodeKey, int], message: str) -> None:
        """Refuse unless the saver holds every file action of these nodes, by node with its flow.

        An agent or task node is judged on what it gets in its flow (its merged surfaces
        where the flow's Flow files allow too), a node with picks on what its flow allows
        at and under the rows it picked, binned nodes, flows, surfaces and rows included.
        The refusal tells, of an agent or task node, only what the surfaces the saver is
        shown give it (`told_access_of_surface_machines`), and of a node with picks all it
        gets, as the node lock tells them. Per node model two queries, then two more and
        the ceiling's.
        """
        machines: dict[_NodeKey, tuple[set[int], list[FileAccessRow]]] = {}
        picks: dict[_NodeKey, dict[NodeFileAccessSlot, list[tuple[str, str]]]] = {}
        for model in {model for model, _ in graph_by_node}:
            node_ids = [node_id for node_model, node_id in graph_by_node if node_model is model]
            if model in _INLINE_SURFACE_ROWS:
                machines |= node_machines(model, model.all_objects.filter(pk__in=node_ids))
            else:
                picks |= {
                    (model, node_id): picks_by_slot
                    for node_id, picks_by_slot in picks_with_binned(model, node_ids).items()
                }
        rows_by_surface = _surface_rows(
            set().union(*(surface_ids for surface_ids, _ in machines.values())),
            include_binned=True,
        )
        flow_access = {
            graph_id: resolve_list(rows)
            for graph_id, rows in flow_rows_with_binned(
                {graph_by_node[key] for key in (*machines, *picks)}
            ).items()
        }

        def flow_of(key: _NodeKey) -> ResolvedAccess:
            return flow_access.get(graph_by_node[key], {})

        access_by_machine = {
            key: intersect(
                resolve_surfaces(
                    [*(rows_by_surface.get(surface_id, []) for surface_id in surface_ids), own_rows]
                ),
                flow_of(key),
            )
            for key, (surface_ids, own_rows) in machines.items()
        }
        picked = [
            slot.picked_access(flow_of(key), picked_items)
            for key, picks_by_slot in picks.items()
            for slot, picked_items in picks_by_slot.items()
        ]

        def told() -> list[ResolvedAccess]:
            return [
                *told_access_of_surface_machines(
                    self._ceiling.shown_surfaces(), machines, rows_by_surface, access_by_machine
                ),
                *picked,
            ]

        try:
            self._ceiling.assert_may_change_node([*access_by_machine.values(), *picked], told=told)
        except NodeLockedError as refusal:
            raise _RunsWithFileAccessDeniedError(refusal=refusal, message=message) from refusal


def _graph_by_node(nodes: Mapping[type[Model], Q], org_id: int | None) -> dict[_NodeKey, int]:
    """The flow of each node of `org_id` matching `nodes`, by node; binned ones included. One query per model."""
    return {
        (model, node_id): graph_id
        for model, matching in nodes.items()
        for node_id, graph_id in model.all_objects.filter(
            matching, graph__org_id=org_id
        ).values_list("pk", "graph_id")
    }


def _nodes_of_agents(agent_definitions: QuerySet) -> dict[type[Model], Q]:
    """The agent and task nodes that use one of these agents, as filters by node model."""
    return {model: Q(agent_definition__in=agent_definitions) for model in _INLINE_SURFACE_ROWS}


def _nodes_running_on_configs(config_lookup: str, value: Model) -> dict[type[Model], Q]:
    """The nodes that run on a config matched by `config_lookup` and `value`, as filters by node model.

    An agent or task node through its agent's own or fallback config, or the default
    agent config while the agent uses the default; a decision table through a prompt's
    config or its decision model config's, its own or fallback config, or the default decision table config while it
    uses the default. The default counts even where every prompt has its own config.

    Args:
        config_lookup: "" to match a config itself, "__model" to match the configs of a model.
    """

    def runs_on(field: str) -> Q:
        return Q(**{f"{field}{config_lookup}": value})

    def default_of(role: DefaultModelRole) -> QuerySet:
        return DefaultModels.objects.filter(runs_on(role.value)).values("org_id")

    agents = AgentDefinition.all_objects.filter(
        runs_on("llm_config")
        | runs_on("fallback_llm_config")
        | Q(use_default_llm_config=True, org_id__in=default_of(DefaultModelRole.AGENT))
    )
    return {
        **_nodes_of_agents(agents),
        ClassificationDecisionTableNode: runs_on("prompt_configs__llm_config")
        | runs_on("prompt_configs__decision_config__llm_config")
        | runs_on("default_llm_config")
        | runs_on("fallback_llm_config")
        | Q(
            use_default_llm_config=True,
            graph__org_id__in=default_of(DefaultModelRole.CLASSIFICATION_DECISION_TABLE),
        ),
    }


def _nodes_with_surface_items(items: str, **matching) -> dict[type[Model], Q]:
    """The agent and task nodes with a surface item matching `matching`, as filters by node model.

    Through a surface the node lists or through its own surface; `items` names the
    item list both kinds of surface have (`knowledge`, `mcp_tools`). Binned items count.
    """

    def through(surface: str) -> Q:
        return Q(**{f"{surface}__{items}__{lookup}": value for lookup, value in matching.items()})

    reaching = through("surface_list") | through("inline_surface")
    return dict.fromkeys(_INLINE_SURFACE_ROWS, reaching)


def _surface_state(state_serializer: serializers.BaseSerializer, surface: Surface) -> dict:
    """The surface as the lock compares it: its comparable state without the fields free of the lock.

    Its items are read with `SURFACE_CONTENT_PREFETCHES`, one query per list.
    """
    prefetch_related_objects([surface], *SURFACE_CONTENT_PREFETCHES)
    return comparable_state(
        state_serializer,
        surface,
        without={*SURFACE_FIELDS_FREE_OF_THE_LOCK, *_SURFACE_FIELDS_JUDGED_ELSEWHERE},
    )


def _changes_a_locked_field(instance: Model, data: Mapping, free_fields: frozenset[str]) -> bool:
    """Whether a save sends a value other than the stored one for a field not in `free_fields`.

    A related row is compared by its id, so the stored one is not read; an unsaved one (a
    model the save creates) is always a change. A name that is no field of the model
    raises `FieldDoesNotExist`.
    """
    for name, value in data.items():
        if name in free_fields:
            continue
        if isinstance(value, Model) and value.pk is None:
            return True
        stored = getattr(instance, instance._meta.get_field(name).attname)
        if getattr(value, "pk", value) != stored:
            return True
    return False
