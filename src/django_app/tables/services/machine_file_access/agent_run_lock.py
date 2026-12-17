"""The node lock beyond the node: what an agent or task node runs on through its agent and LLM configs.

An agent or task node runs with its agent definition's name, instructions, model choice
and limits, and sends what it works on, file content included, to the LLM configs the
definition runs on: its own config or the organization's default agent config, and its
fallback, each calling its model by the model's name and provider. Changing any of these
changes what the node does with its file access, so it needs every file action of every
agent or task node that runs on it, what the node gets in its flow (`effective_rows`), as
the node lock (`NodeFileAccessLock`) asks of a change of the node itself. Nodes of flows
in the recycle bin count: a restore runs them with the change. Deleting a definition, a
config or a model is not judged here.
"""

from collections.abc import Mapping

from agents.models.agent_models import AgentDefinition
from ai_models.models import DefaultModels, LLMConfig, LLMModel
from django.db.models import Model, Q, QuerySet
from tables.services.machine_file_access.ceiling import MachineFileAccessCeiling
from tables.services.machine_file_access.errors import (
    NodeLockedError,
    _RunsWithFileAccessDeniedError,
)
from tables.services.machine_file_access.flow_cap import effective_rows
from tables.services.machine_file_access.flow_files import flow_rows_with_binned
from tables.services.machine_file_access.node_lock import told_rows_of_surface_node
from tables.services.machine_file_access.rows import (
    _INLINE_SURFACE_ROWS,
    _surface_rows,
    shown_row_sets,
)
from tables.services.machine_file_access.tool_lock import node_machines

# What a save may change on an agent definition that a node locked for the saver runs on:
# its description, its client data (metadata), its group, and its default surfaces, which
# reach its realtime chat and are judged there (`_assert_agent_default_surfaces_may_be_set`).
# Its name is locked: the agent's prompt carries it. Every other field the save sends is
# locked, so a field added later is locked without anyone listing it.
AGENT_DEFINITION_FIELDS_FREE_OF_THE_LOCK = frozenset(
    {"description", "metadata", "group", "default_surfaces"}
)

# What a save may change on an LLM config that a node locked for the saver runs on: its
# name, its visibility in pickers, its tags, and its context window, which only knowledge
# search reads. Every other field is locked, as above.
LLM_CONFIG_FIELDS_FREE_OF_THE_LOCK = frozenset(
    {"custom_name", "is_visible", "tags", "context_window"}
)

# The fields of a model that say where a config on it sends content: LiteLLM routes a
# request by the model's name (a vendor prefix, or a URL) and its provider.
LLM_MODEL_ROUTING_FIELDS = ("name", "llm_provider")

_AGENT_LOCKED = (
    "You can't change what this agent runs: a node that uses it has file access "
    "your role doesn't have."
)
_LLM_CONFIG_LOCKED = (
    "You can't change where this LLM config sends content: a node that runs on it has "
    "file access your role doesn't have."
)
_LLM_MODEL_LOCKED = (
    "You can't change where this model sends content: a node that runs on it has file "
    "access your role doesn't have."
)
_DEFAULT_AGENT_CONFIG_LOCKED = (
    "You can't change the default agent model: a node that runs on it has file access "
    "your role doesn't have."
)


class AgentRunLock:
    """Who may change what agent and task nodes run on: their agent definition and LLM configs.

    The saver must hold every file action of every agent or task node that runs on what
    the save changes, under the delegation ceiling. The refusal is the node lock's
    (`MachineFileAccessCeiling.assert_may_change_node`): it names files only from the
    surfaces the saver is shown, and never the node or its flow.

    Each check runs before anything is written, inside the save's transaction and after
    the organization's checked-save lock (`lock_org_checked_saves`).
    """

    def __init__(self, ceiling: MachineFileAccessCeiling):
        self._ceiling = ceiling

    def assert_may_change_agent(self, agent_definition: AgentDefinition, data: Mapping) -> None:
        """Refuse a save that changes what the agent runs, unless the saver holds the access of every node using it.

        A field of `AGENT_DEFINITION_FIELDS_FREE_OF_THE_LOCK`, and a value sent as it is
        stored, change nothing and read nothing.

        Raises:
            MachineFileAccessDeniedError: The save changes a locked field and a node using
                the agent has a file action the saver may not hand out.
        """
        if not _changes_a_locked_field(
            agent_definition, data, AGENT_DEFINITION_FIELDS_FREE_OF_THE_LOCK
        ):
            return
        self._assert_holds_access_of_nodes_running(
            AgentDefinition.all_objects.filter(pk=agent_definition.pk),
            agent_definition.org_id,
            _AGENT_LOCKED,
        )

    def assert_may_change_llm_config(self, config: LLMConfig, data: Mapping) -> None:
        """Refuse a save that changes how the config calls its model, unless the saver holds the access of every node running on it.

        A node runs on the config through an agent that has it as its own config or its
        fallback, or that uses the organization default while the config is the default
        agent config. A field of `LLM_CONFIG_FIELDS_FREE_OF_THE_LOCK`, and a value sent
        as it is stored, change nothing and read nothing.

        Raises:
            MachineFileAccessDeniedError: The save changes a locked field and a node
                running on the config has a file action the saver may not hand out.
        """
        if not _changes_a_locked_field(config, data, LLM_CONFIG_FIELDS_FREE_OF_THE_LOCK):
            return
        default_of_its_organization = DefaultModels.objects.filter(agent_llm_config=config).values(
            "org_id"
        )
        self._assert_holds_access_of_nodes_running(
            AgentDefinition.all_objects.filter(
                Q(llm_config=config)
                | Q(fallback_llm_config=config)
                | Q(use_default_llm_config=True, org_id__in=default_of_its_organization)
            ),
            config.org_id,
            _LLM_CONFIG_LOCKED,
        )

    def assert_may_change_llm_model(self, model: LLMModel, data: Mapping) -> None:
        """Refuse a rename or a provider move of a model, unless the saver holds the access of every node running on it.

        A node runs on the model through an agent whose own or fallback config uses it,
        or that uses the organization default while the default agent config uses it.
        Only `LLM_MODEL_ROUTING_FIELDS` are judged, and only a value other than the
        stored one.

        Raises:
            MachineFileAccessDeniedError: The save changes where the model sends content
                and a node running on it has a file action the saver may not hand out.
        """
        routing = {name: data[name] for name in LLM_MODEL_ROUTING_FIELDS if name in data}
        if not _changes_a_locked_field(model, routing, frozenset()):
            return
        default_on_the_model = DefaultModels.objects.filter(agent_llm_config__model=model).values(
            "org_id"
        )
        self._assert_holds_access_of_nodes_running(
            AgentDefinition.all_objects.filter(
                Q(llm_config__model=model)
                | Q(fallback_llm_config__model=model)
                | Q(use_default_llm_config=True, org_id__in=default_on_the_model)
            ),
            model.org_id,
            _LLM_MODEL_LOCKED,
        )

    def assert_may_change_default_agent_config(self, org_id: int) -> None:
        """Refuse a new default agent config, unless the saver holds the access of every node whose agent uses the default.

        Call it only for a save that changes which config is the organization's default
        agent config.

        Raises:
            MachineFileAccessDeniedError: A node whose agent uses the organization
                default has a file action the saver may not hand out.
        """
        self._assert_holds_access_of_nodes_running(
            AgentDefinition.all_objects.filter(org_id=org_id, use_default_llm_config=True),
            org_id,
            _DEFAULT_AGENT_CONFIG_LOCKED,
        )

    def _assert_holds_access_of_nodes_running(
        self, agent_definitions: QuerySet, org_id: int | None, message: str
    ) -> None:
        """Refuse unless the saver holds every file action of the agent and task nodes using these agents.

        Each node is judged on what it gets in its flow (`effective_rows`), binned nodes,
        flows and surfaces included; the refusal tells only what the surfaces the saver is
        shown give the nodes. One query per node model when no node uses the agents; three
        per node model, two more and the ceiling's otherwise.
        """
        machines: dict[tuple[type[Model], int], tuple[set[int], list]] = {}
        graph_by_node: dict[tuple[type[Model], int], int] = {}
        for model in _INLINE_SURFACE_ROWS:
            graph_by_node_id = dict(
                model.all_objects.filter(
                    graph__org_id=org_id, agent_definition__in=agent_definitions
                ).values_list("pk", "graph_id")
            )
            if not graph_by_node_id:
                continue
            machines |= node_machines(
                model, model.all_objects.filter(pk__in=graph_by_node_id.keys())
            )
            graph_by_node |= {
                (model, node_id): graph_id for node_id, graph_id in graph_by_node_id.items()
            }
        if not machines:
            return

        rows_by_surface = _surface_rows(
            set().union(*(surface_ids for surface_ids, _ in machines.values())),
            include_binned=True,
        )
        flow_rows = flow_rows_with_binned(graph_by_node.values())
        rows_by_node = {
            key: effective_rows(
                [*(rows_by_surface.get(surface_id, []) for surface_id in surface_ids), own_rows],
                flow_rows.get(graph_by_node[key], []),
            )
            for key, (surface_ids, own_rows) in machines.items()
        }

        def told_rows():
            shown = shown_row_sets(
                self._ceiling.shown_surfaces(),
                machines,
                lambda surface_id: rows_by_surface.get(surface_id, []),
            )
            return [
                row
                for key, rows in rows_by_node.items()
                for row in told_rows_of_surface_node(
                    shown.get(key, []), flow_rows.get(graph_by_node[key], []), rows
                )
            ]

        try:
            self._ceiling.assert_may_change_node(
                [row for rows in rows_by_node.values() for row in rows], told_rows=told_rows
            )
        except NodeLockedError as refusal:
            raise _RunsWithFileAccessDeniedError(refusal=refusal, message=message) from refusal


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
