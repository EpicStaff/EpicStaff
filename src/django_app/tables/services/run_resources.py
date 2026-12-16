"""What a run uses: every row it reaches from the row it starts from.

`run_references()` and `RUN_SECRET_MARKERS` are the walk; no other code decides what a run
touches. `run_references()` is `TABLES_RUN_REFERENCES` plus the rows other apps register
from their `ready()` with `register_run_references`, for their own models. A `FollowField` row follows a forward FK, O2O or auto-through M2M by id, whatever the
target's recycle-bin state, because a run would use the target or fail on it. A
`FollowChildren` row follows the live rows of a child model (its default manager) whose FK
points at a reached row, as a run reads them. A `FollowSecretMarkers` row follows the
`epicstaff_secret(<name>)` markers of a header or connection field by name, to the secret a
run resolves for it. The walk is deliberately broad: an agent counts with both LLM configs, all its default
surfaces and its voice configs, a collection with every RAG's embedder and LLM, and a
folder a node picks from its flow's Flow files, or a surface names, with every file under
it. Over-counting shows in what a suspension stops; a missed reference would let a run use
something it should not.

A `FollowOrgDefault` row follows, for a row that uses its organization's default model
(`UsesDefaultModelConfig`), the config that default holds now, as a run resolves it when it
starts.

Adding a reference (a new node type, a new FK on a model the walk reaches, a new child row):
add a `FollowField` or `FollowChildren` row (to the app's own registered rows for a model
of another app), or an entry in `RUN_REFERENCE_EXEMPTIONS` or
`RUN_TRAVERSAL_STOPS` with the reason it is not followed. A new field a run resolves markers
in (a field whose name ends in `extra_headers` or `connection`) gets a `FollowSecretMarkers`
row. A model the walk reaches that uses `UsesDefaultModelConfig` gets a `FollowOrgDefault`
row.
`tests/plugins_tests/test_run_resource_collector_coverage.py` fails until one is added.
"""

from collections import defaultdict, deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cache, reduce
from operator import or_
from types import MappingProxyType

from django.apps import apps
from django.db.models import Q
from tables.services.run_admission import RunKind, RunSubject
from tables.services.secrets.secret_resolver import extract_secret_marker_names


@dataclass(frozen=True, order=True)
class ResourceRef:
    """One row: `model_label` is `Model._meta.label`, for example "tables.Graph"."""

    model_label: str
    pk: int


@dataclass(frozen=True)
class RunResources:
    """What one run uses.

    Attributes:
        refs: Every row the walk reached, the start row included.
        storage_prefixes: Org-relative paths, ending in "/", of the storage folders the
            walk reached. Every file under one of them counts as used.
        secret_marker_names: Every name the `epicstaff_secret(<name>)` markers of the reached
            rows name, whether a secret has the name or not. The secrets a run resolves them
            to are in `refs`.
    """

    refs: frozenset[ResourceRef]
    storage_prefixes: frozenset[str]
    secret_marker_names: frozenset[str] = frozenset()

    def pks_of(self, model_label: str) -> frozenset[int]:
        """Return the ids of the reached rows of `model_label`."""
        return frozenset(ref.pk for ref in self.refs if ref.model_label == model_label)


@dataclass(frozen=True)
class FollowField:
    """Follow a forward FK, O2O or auto-through M2M `field` of `model`."""

    model: str
    field: str


@dataclass(frozen=True)
class FollowChildren:
    """Follow the live rows of `child` whose FK or O2O `fk` points at a reached row."""

    child: str
    fk: str


@dataclass(frozen=True)
class FollowSecretMarkers:
    """Follow the `epicstaff_secret(<name>)` markers in the dict field `field` of `model`.

    A marker binds by name when a run starts, not by id when it is written: the run sends the
    live secret of that name in its organization (`SecretResolver.resolve_named`). So a marker
    reaches that secret, looked up in the organization of the row holding the marker; a name no
    live secret has reaches nothing, as the run would fail on it.
    """

    model: str
    field: str


@dataclass(frozen=True)
class FollowOrgDefault:
    """Follow the organization default a row of `model` runs on while it uses it.

    `model` uses `UsesDefaultModelConfig`: while a row's `use_default_llm_config` is on, a
    run resolves its LLM config from the `DefaultModels` row of the row's organization,
    under the model's `default_model_role`. The walk reaches the config that default holds
    now. `org_lookup` is the lookup from the row to its organization's id; the walk reads it,
    and the flag, in the same query as the row's other fields.
    """

    model: str
    org_lookup: str


# The walk over the models of the apps that ship with `tables`; other apps add theirs with
# `register_run_references`. The whole walk is `run_references()`.
TABLES_RUN_REFERENCES: tuple[FollowField | FollowChildren, ...] = (
    # Every node type of a flow, even one without references, so a reference added to it
    # later is caught by the coverage test. Subflows enter through SubGraphNode.subgraph.
    FollowChildren("tables.PythonNode", "graph"),
    FollowChildren("tables.KnowledgeNode", "graph"),
    FollowChildren("tables.KeyValueNode", "graph"),
    FollowChildren("tables.SubGraphNode", "graph"),
    FollowChildren("tables.WebhookTriggerNode", "graph"),
    FollowChildren("tables.TelegramTriggerNode", "graph"),
    FollowChildren("tables.ClassificationDecisionTableNode", "graph"),
    FollowChildren("tables.TaskNode", "graph"),
    FollowChildren("tables.AgentNode", "graph"),
    FollowChildren("tables.FileExtractorNode", "graph"),
    FollowChildren("tables.AudioTranscriptionNode", "graph"),
    FollowChildren("tables.EndNode", "graph"),
    FollowChildren("tables.StartNode", "graph"),
    FollowChildren("tables.Edge", "graph"),
    FollowChildren("tables.DecisionTableNode", "graph"),
    FollowChildren("tables.ScheduleTriggerNode", "graph"),
    # Nodes.
    FollowField("tables.SubGraphNode", "subgraph"),
    FollowField("tables.PythonNode", "python_code"),
    FollowField("tables.WebhookTriggerNode", "python_code"),
    FollowField("tables.WebhookTriggerNode", "webhook_trigger"),
    FollowField("tables.TelegramTriggerNode", "webhook_trigger"),
    FollowField("tables.TelegramTriggerNode", "telegram_bot_api_key_secret"),
    FollowChildren("tables.TelegramTriggerNodeField", "telegram_trigger_node"),
    FollowField("tables.KnowledgeNode", "source_collection"),
    FollowChildren("tables.KnowledgeNodeNaiveRagSearchConfig", "knowledge_node"),
    FollowChildren("tables.KnowledgeNodeGraphRagBasicSearchConfig", "knowledge_node"),
    FollowChildren("tables.KnowledgeNodeGraphRagLocalSearchConfig", "knowledge_node"),
    FollowChildren("tables.KnowledgeNodeGraphRagGlobalSearchConfig", "knowledge_node"),
    FollowChildren("tables.KnowledgeNodeGraphRagDriftSearchConfig", "knowledge_node"),
    FollowField("tables.KeyValueNode", "key_value_table"),
    FollowField("tables.ClassificationDecisionTableNode", "default_llm_config"),
    FollowField("tables.ClassificationDecisionTableNode", "fallback_llm_config"),
    FollowField("tables.ClassificationDecisionTableNode", "pre_python_code"),
    FollowField("tables.ClassificationDecisionTableNode", "post_python_code"),
    FollowChildren("tables.ClassificationDecisionTablePrompt", "cdt_node"),
    FollowField("tables.ClassificationDecisionTablePrompt", "llm_config"),
    FollowField("tables.ClassificationDecisionTablePrompt", "system_one_config"),
    FollowChildren("tables.ClassificationConditionGroup", "classification_decision_table_node"),
    FollowChildren(
        "tables.ClassificationConditionGroupSection", "classification_decision_table_node"
    ),
    FollowChildren("tables.ConditionGroup", "decision_table_node"),
    FollowChildren("tables.Condition", "condition_group"),
    FollowField("tables.TaskNode", "agent_definition"),
    FollowField("tables.TaskNode", "surface_list"),
    FollowChildren("agents.InlineSurface", "task_node"),
    FollowField("tables.AgentNode", "agent_definition"),
    FollowField("tables.AgentNode", "surface_list"),
    FollowChildren("agents.AgentInlineSurface", "agent_node"),
    FollowChildren("tables.AgentNodeTask", "agent_node"),
    # The rows of its flow's Flow files a node picks. A row no node picks is reached by
    # no code; what an agent reaches of it is a file of its surfaces, followed below.
    FollowField("tables.PythonNode", "graph_storage_file_permissions"),
    FollowField("tables.WebhookTriggerNode", "graph_storage_file_permissions"),
    FollowField("tables.FileExtractorNode", "graph_storage_file_permissions"),
    FollowField("tables.AudioTranscriptionNode", "graph_storage_file_permissions"),
    FollowField("tables.ClassificationDecisionTableNode", "pre_graph_storage_file_permissions"),
    FollowField("tables.ClassificationDecisionTableNode", "post_graph_storage_file_permissions"),
    FollowField("tables.GraphStorageFilePermission", "storage_file"),
    # Surfaces: every item, whatever its allow or deny mode.
    FollowChildren("agents.SurfacePythonTool", "surface"),
    FollowField("agents.SurfacePythonTool", "python_tool"),
    FollowChildren("agents.SurfaceMcpTool", "surface"),
    FollowField("agents.SurfaceMcpTool", "mcp_tool"),
    FollowChildren("agents.SurfaceKnowledge", "surface"),
    FollowField("agents.SurfaceKnowledge", "collection"),
    FollowChildren("agents.SurfaceStorageItem", "surface"),
    FollowField("agents.SurfaceStorageItem", "storage_file"),
    FollowChildren("agents.InlineSurfacePythonTool", "inline_surface"),
    FollowField("agents.InlineSurfacePythonTool", "python_tool"),
    FollowChildren("agents.InlineSurfaceMcpTool", "inline_surface"),
    FollowField("agents.InlineSurfaceMcpTool", "mcp_tool"),
    FollowChildren("agents.InlineSurfaceKnowledge", "inline_surface"),
    FollowField("agents.InlineSurfaceKnowledge", "collection"),
    FollowChildren("agents.InlineSurfaceStorageItem", "inline_surface"),
    FollowField("agents.InlineSurfaceStorageItem", "storage_file"),
    FollowChildren("agents.AgentInlineSurfacePythonTool", "agent_inline_surface"),
    FollowField("agents.AgentInlineSurfacePythonTool", "python_tool"),
    FollowChildren("agents.AgentInlineSurfaceMcpTool", "agent_inline_surface"),
    FollowField("agents.AgentInlineSurfaceMcpTool", "mcp_tool"),
    FollowChildren("agents.AgentInlineSurfaceKnowledge", "agent_inline_surface"),
    FollowField("agents.AgentInlineSurfaceKnowledge", "collection"),
    FollowChildren("agents.AgentInlineSurfaceStorageItem", "agent_inline_surface"),
    FollowField("agents.AgentInlineSurfaceStorageItem", "storage_file"),
    FollowChildren("agents.SurfaceNaiveSearchConfig", "surface_knowledge"),
    FollowChildren("agents.SurfaceGraphBasicSearchConfig", "surface_knowledge"),
    FollowChildren("agents.SurfaceGraphLocalSearchConfig", "surface_knowledge"),
    FollowChildren("agents.SurfaceGraphGlobalSearchConfig", "surface_knowledge"),
    FollowChildren("agents.SurfaceGraphDriftSearchConfig", "surface_knowledge"),
    FollowChildren("agents.InlineSurfaceNaiveSearchConfig", "surface_knowledge"),
    FollowChildren("agents.InlineSurfaceGraphBasicSearchConfig", "surface_knowledge"),
    FollowChildren("agents.InlineSurfaceGraphLocalSearchConfig", "surface_knowledge"),
    FollowChildren("agents.InlineSurfaceGraphGlobalSearchConfig", "surface_knowledge"),
    FollowChildren("agents.InlineSurfaceGraphDriftSearchConfig", "surface_knowledge"),
    FollowChildren("agents.AgentInlineSurfaceNaiveSearchConfig", "surface_knowledge"),
    FollowChildren("agents.AgentInlineSurfaceGraphBasicSearchConfig", "surface_knowledge"),
    FollowChildren("agents.AgentInlineSurfaceGraphLocalSearchConfig", "surface_knowledge"),
    FollowChildren("agents.AgentInlineSurfaceGraphGlobalSearchConfig", "surface_knowledge"),
    FollowChildren("agents.AgentInlineSurfaceGraphDriftSearchConfig", "surface_knowledge"),
    # Agents: an agent counts with everything it references, for every place it runs.
    FollowField("agents.AgentDefinition", "llm_config"),
    FollowField("agents.AgentDefinition", "fallback_llm_config"),
    FollowChildren("agents.AgentDefaultSurface", "agent_definition"),
    FollowField("agents.AgentDefaultSurface", "surface"),
    FollowChildren("agents.Surface", "owner_agent"),
    # Tools and code.
    FollowField("tables.PythonCodeTool", "python_code"),
    FollowField("tables.PythonCode", "secrets"),
    # The venv the code runs in. Its custom libraries are not reached: a venv names them
    # inside the sandbox, by name, with no link in this database for the walk to follow.
    FollowField("tables.PythonCode", "venv"),
    FollowField("tables.McpTool", "auth_secret"),
    # Knowledge: every RAG of a collection, not only the one a node picks.
    FollowChildren("tables.BaseRagType", "source_collection"),
    FollowChildren("tables.NaiveRag", "base_rag_type"),
    FollowField("tables.NaiveRag", "embedder"),
    FollowChildren("tables.GraphRag", "base_rag_type"),
    FollowField("tables.GraphRag", "embedder"),
    FollowField("tables.GraphRag", "llm"),
    # Model configs.
    FollowField("ai_models.LLMConfig", "model"),
    FollowField("ai_models.LLMConfig", "api_key_secret"),
    FollowField("tables.SystemOneConfig", "api_key_secret"),
    FollowField("tables.SystemOneConfig", "llm_config"),
    FollowField("ai_models.EmbeddingConfig", "model"),
    FollowField("ai_models.EmbeddingConfig", "api_key_secret"),
    # Webhooks.
    FollowChildren("tables.WebhookTriggerAuth", "trigger"),
    FollowField("tables.WebhookTriggerAuth", "secret"),
)

# Every field whose markers a run resolves (`SecretResolver` fills each payload field whose
# name ends in `extra_headers` or `connection` from these).
RUN_SECRET_MARKERS: tuple[FollowSecretMarkers, ...] = (
    FollowSecretMarkers("ai_models.LLMConfig", "extra_headers"),
    FollowSecretMarkers("ai_models.LLMConfig", "connection"),
    FollowSecretMarkers("ai_models.EmbeddingConfig", "extra_headers"),
    FollowSecretMarkers("ai_models.EmbeddingConfig", "connection"),
)

# Every model the walk reaches that can run on its organization's default model.
RUN_ORG_DEFAULTS: tuple[FollowOrgDefault, ...] = (
    FollowOrgDefault("agents.AgentDefinition", "org_id"),
    FollowOrgDefault("tables.ClassificationDecisionTableNode", "graph__org_id"),
)

# Forward references of a model the walk reaches that it does not follow: (model, field).
RUN_REFERENCE_EXEMPTIONS: Mapping[tuple[str, str], str] = MappingProxyType(
    {
        ("agents.Surface", "owner_agent"): (
            "The owner agent is not used by a node that uses the surface."
        ),
        ("tables.GraphRag", "agents"): "Legacy crew agents, which never run in a flow.",
        ("tables.NaiveRag", "agents"): "Legacy crew agents, which never run in a flow.",
        ("tables.ClassificationConditionGroup", "prompt"): (
            "Names a prompt of the same decision table by its key; a run reads the prompts "
            "as children of the table."
        ),
        ("tables.ClassificationConditionGroup", "section"): (
            "A display section of the same decision table."
        ),
        ("tables.AgentNodeTask", "context_tasks"): "Earlier tasks of the same agent node.",
        ("tables.GraphStorageFilePermission", "graph"): (
            "The flow of the node that picks the row, which holds the node."
        ),
    }
)

# Child rows of a model the walk reaches that it does not follow: (child model, fk).
_ROLE_RULE_ON_ITEM = "A role's own rule on the item: who may use it, never what a run reads."
RUN_TRAVERSAL_STOPS: Mapping[tuple[str, str], str] = MappingProxyType(
    {
        ("tables.CrewNode", "graph"): "Crew nodes are never part of a run.",
        ("tables.GraphNote", "graph"): "Canvas notes.",
        ("tables.GraphVersion", "graph"): "Saved history; a run uses the current flow.",
        ("tables.GraphOrganization", "graph"): "Persistent-variable values.",
        ("tables.GraphOrganizationUser", "graph"): "Persistent-variable values.",
        ("tables.FlowAssistant", "graph"): "The flow assistant works outside runs.",
        ("tables.Session", "graph"): "A run's own record.",
        ("tables.KeyValueTableEntry", "table"): "The table's data.",
        ("tables.SessionStorageFile", "storage_file"): "Run outputs.",
        ("tables.NodeStorageAccessItem", "storage_file"): (
            "A node's own file access list, which no run reads."
        ),
        ("tables.DocumentMetadata", "source_collection"): "The collection's indexed documents.",
        ("tables.NaiveRagDocumentConfig", "naive_rag"): "Index data of the RAG.",
        ("tables.GraphRagDocument", "graph_rag"): "Index data of the RAG.",
        ("tables.AgentNaiveRag", "naive_rag"): "A legacy crew-agent link.",
        ("tables.AgentGraphRag", "graph_rag"): "A legacy crew-agent link.",
        ("tables.PythonCodeToolConfig", "tool"): (
            "Tool settings used only by legacy crew agents, which never run in a flow."
        ),
        ("tables.AgentPythonCodeTools", "pythoncodetool"): "A legacy crew-agent link.",
        ("tables.TaskPythonCodeTools", "tool"): "A legacy crew-task link.",
        ("tables.AgentMcpTools", "mcptool"): "A legacy crew-agent link.",
        ("tables.TaskMcpTools", "tool"): "A legacy crew-task link.",
        ("tables.PythonCodeToolFavorite", "tool"): "A person's favourites.",
        ("tables.McpToolFavorite", "tool"): "A person's favourites.",
        ("ai_models.LLMModelFavorite", "llm_model"): "A person's favourites.",
        ("rbac.RoleFlowEntityPermission", "graph"): _ROLE_RULE_ON_ITEM,
        ("rbac.RoleAgentEntityPermission", "agent_definition"): _ROLE_RULE_ON_ITEM,
        ("rbac.RolePythonToolEntityPermission", "python_code_tool"): _ROLE_RULE_ON_ITEM,
        ("rbac.RoleMcpToolEntityPermission", "mcp_tool"): _ROLE_RULE_ON_ITEM,
        ("rbac.RoleKnowledgeSourceEntityPermission", "source_collection"): _ROLE_RULE_ON_ITEM,
        ("rbac.RoleSecretEntityPermission", "secret"): _ROLE_RULE_ON_ITEM,
        ("rbac.RoleFileEntityPermission", "storage_file"): _ROLE_RULE_ON_ITEM,
    }
)

# The row each kind of run starts from, for the kinds `tables` starts; other apps add theirs
# with `register_run_references`. All of them: `run_start_models()`.
TABLES_RUN_START_MODELS: Mapping[RunKind, str] = MappingProxyType(
    {
        RunKind.FLOW: "tables.Graph",
        RunKind.CODE: "tables.PythonCode",
        RunKind.LLM_CONFIG: "ai_models.LLMConfig",
        RunKind.EMBEDDING_CONFIG: "ai_models.EmbeddingConfig",
    }
)

_registered_references: list[FollowField | FollowChildren] = []
_registered_start_models: dict[RunKind, str] = {}


def register_run_references(
    references: Iterable[FollowField | FollowChildren],
    start_models: Mapping[RunKind, str] | None = None,
) -> None:
    """Add another app's rows to the walk, and the rows its kinds of run start from.

    Called from the app's `ready()`, before any run is admitted.
    """
    _registered_references.extend(references)
    _registered_start_models.update(start_models or {})
    _walk_plan.cache_clear()
    _node_storage_plan.cache_clear()
    _code_holder_plan.cache_clear()


def run_references() -> tuple[FollowField | FollowChildren, ...]:
    """Return the whole walk: `TABLES_RUN_REFERENCES` and every registered reference."""
    return (*TABLES_RUN_REFERENCES, *_registered_references)


def run_start_models() -> Mapping[RunKind, str]:
    """Return the row each kind of run starts from, registered kinds included."""
    return MappingProxyType({**TABLES_RUN_START_MODELS, **_registered_start_models})


_GRAPH = "tables.Graph"
_DEFAULT_MODELS = "ai_models.DefaultModels"
_USE_DEFAULT_FLAG = "use_default_llm_config"
_PYTHON_CODE = "tables.PythonCode"
_SECRET = "tables.Secret"
_STORAGE_FILE = "tables.StorageFile"
_FLOW_FILE_ROW = "tables.GraphStorageFilePermission"
_FOLDER = "folder"
# The column of a marker's row that names the organization its markers resolve in.
_ORGANIZATION_COLUMN = "org_id"


class RunResourceCollector:
    """Collect what runs use by walking `run_references()` from their start rows.

    The number of queries depends on the table and on how deep references go (subflows
    of subflows), never on how many nodes, flows or rows there are. The walk follows ids,
    and callers match the result against their own organization's rows; organizations
    play a part only where a run looks something up in one: a secret named by a marker,
    and the default model a row uses (each in the organization of the row).

    A code run (`RunKind.CODE`) walks the code itself (its secrets) and adds, without
    walking them, the rows that hold it: a tool with that code, or the flow of a node with
    that code. A test run of one node of a flow is therefore never refused because another
    node of the same flow uses something. The files and folders of the rows of Flow files
    that node picks count too, since the test run can reach them.
    """

    def collect(self, subject: RunSubject) -> RunResources:
        """Return what the run of `subject` uses."""
        return self.collect_many(subject.kind, [subject.subject_id])[subject.subject_id]

    def collect_many(self, kind: RunKind, subject_ids: Iterable[int]) -> dict[int, RunResources]:
        """Return what each run uses, keyed by subject id, in one walk for all of them.

        Ids are read as integers, so an id given as text still matches its row. Ids of rows
        that do not exist give resources holding only their start ref.
        """
        start_model = run_start_models()[kind]
        starts = {
            int(subject_id): ResourceRef(start_model, int(subject_id)) for subject_id in subject_ids
        }
        if not starts:
            return {}
        walk = _Walk(_walk_plan())
        walk.run(starts.values())
        used = {subject_id: walk.reachable_from(start) for subject_id, start in starts.items()}
        folder_paths = walk.folder_paths()
        if kind == RunKind.CODE:
            folder_paths |= _add_code_holders(starts, used)
        return {
            subject_id: RunResources(
                refs=frozenset(refs),
                storage_prefixes=frozenset(
                    folder_paths[ref.pk]
                    for ref in refs
                    if ref.model_label == _STORAGE_FILE and ref.pk in folder_paths
                ),
                secret_marker_names=walk.secret_marker_names(refs),
            )
            for subject_id, refs in used.items()
        }


def unqueried_child_references() -> frozenset[FollowChildren]:
    """Return the `FollowChildren` rows the walk never queries.

    Their child model has no reference of its own to follow, so its rows can lead nowhere
    and are left out of `RunResources.refs`.
    """
    return _walk_plan().unqueried_children


@dataclass(frozen=True)
class _ForwardField:
    attname: str
    target: str


@dataclass(frozen=True)
class _ManyToManyField:
    through_label: str
    source_attname: str
    target_attname: str
    target: str


@dataclass(frozen=True)
class _ChildLink:
    child: str
    fk_attname: str


@dataclass(frozen=True)
class _CodeSlot:
    code_attname: str


@dataclass(frozen=True)
class _CodeHolder:
    model: str
    slots: tuple[_CodeSlot, ...]
    root: str
    root_attname: str


@dataclass(frozen=True)
class _OrgDefault:
    org_lookup: str
    # The `DefaultModels` column the row runs on, and the model it points at.
    role_attname: str
    target: str


@dataclass(frozen=True)
class _WalkPlan:
    forward_fields: Mapping[str, tuple[_ForwardField, ...]]
    # The header fields whose markers are followed, by model, as column names.
    marker_fields: Mapping[str, tuple[str, ...]]
    many_to_many_fields: Mapping[str, tuple[_ManyToManyField, ...]]
    child_links: Mapping[str, tuple[_ChildLink, ...]]
    # Child links whose child also points forward at another row of the parent's model
    # (a subflow node: its flow, and the flow it runs). Followed to a fixpoint.
    recursive_links: Mapping[str, tuple[_ChildLink, ...]]
    unqueried_children: frozenset[FollowChildren]
    model_order: tuple[str, ...]
    org_defaults: Mapping[str, _OrgDefault] = MappingProxyType({})


@cache
def _walk_plan() -> _WalkPlan:
    return _build_plan(run_references(), RUN_SECRET_MARKERS, RUN_ORG_DEFAULTS)


@cache
def _node_storage_plan() -> _WalkPlan:
    """The part of the walk that reaches the files a flow node's code may access.

    Taken from `run_references()`: the rows of its flow's Flow files the node picks, and
    the rows' files and folders.
    """
    fields = [reference for reference in run_references() if isinstance(reference, FollowField)]
    picks = [
        reference
        for reference in fields
        if _related_label(reference.model, reference.field) == _FLOW_FILE_ROW
    ]
    row_files = [
        reference
        for reference in fields
        if reference.model == _FLOW_FILE_ROW
        and _related_label(reference.model, reference.field) == _STORAGE_FILE
    ]
    return _build_plan((*picks, *row_files))


def _related_label(model_label: str, field_name: str) -> str:
    return apps.get_model(model_label)._meta.get_field(field_name).related_model._meta.label


def _build_plan(
    references: tuple[FollowField | FollowChildren, ...],
    secret_markers: tuple[FollowSecretMarkers, ...] = (),
    org_defaults: tuple[FollowOrgDefault, ...] = (),
) -> _WalkPlan:
    forward_fields: dict[str, list[_ForwardField]] = defaultdict(list)
    marker_fields: dict[str, list[str]] = defaultdict(list)
    for marker in secret_markers:
        marker_fields[marker.model].append(
            apps.get_model(marker.model)._meta.get_field(marker.field).attname
        )
    org_default_plan: dict[str, _OrgDefault] = {}
    for org_default in org_defaults:
        role_field = apps.get_model(_DEFAULT_MODELS)._meta.get_field(
            apps.get_model(org_default.model).default_model_role
        )
        org_default_plan[org_default.model] = _OrgDefault(
            org_lookup=org_default.org_lookup,
            role_attname=role_field.attname,
            target=role_field.related_model._meta.label,
        )
    many_to_many_fields: dict[str, list[_ManyToManyField]] = defaultdict(list)
    children: list[tuple[str, FollowChildren, _ChildLink]] = []
    for reference in references:
        if isinstance(reference, FollowField):
            field = apps.get_model(reference.model)._meta.get_field(reference.field)
            target = field.related_model._meta.label
            if field.many_to_many:
                through = field.remote_field.through
                many_to_many_fields[reference.model].append(
                    _ManyToManyField(
                        through_label=through._meta.label,
                        source_attname=through._meta.get_field(field.m2m_field_name()).attname,
                        target_attname=through._meta.get_field(
                            field.m2m_reverse_field_name()
                        ).attname,
                        target=target,
                    )
                )
            else:
                forward_fields[reference.model].append(_ForwardField(field.attname, target))
        else:
            field = apps.get_model(reference.child)._meta.get_field(reference.fk)
            parent = field.related_model._meta.label
            children.append((parent, reference, _ChildLink(reference.child, field.attname)))

    # A model leads somewhere if it has a field to follow, or a child that leads somewhere.
    leads_somewhere = (
        set(forward_fields) | set(marker_fields) | set(many_to_many_fields) | set(org_default_plan)
    )
    grew = True
    while grew:
        grew = False
        for parent, _, link in children:
            if link.child in leads_somewhere and parent not in leads_somewhere:
                leads_somewhere.add(parent)
                grew = True

    child_links: dict[str, list[_ChildLink]] = defaultdict(list)
    recursive_links: dict[str, list[_ChildLink]] = defaultdict(list)
    unqueried_children = set()
    for parent, reference, link in children:
        if link.child not in leads_somewhere:
            unqueried_children.add(reference)
        elif any(
            field.target == parent and field.attname != link.fk_attname
            for field in forward_fields.get(link.child, ())
        ):
            recursive_links[parent].append(link)
        else:
            child_links[parent].append(link)

    leads_to: dict[str, set[str]] = defaultdict(set)
    for model, fields in forward_fields.items():
        leads_to[model] |= {field.target for field in fields}
    for model in marker_fields:
        leads_to[model].add(_SECRET)
    for model, fields in many_to_many_fields.items():
        leads_to[model] |= {field.target for field in fields}
    for model, org_default in org_default_plan.items():
        leads_to[model].add(org_default.target)
    for parent, links in (*child_links.items(), *recursive_links.items()):
        leads_to[parent] |= {link.child for link in links}

    return _WalkPlan(
        forward_fields=MappingProxyType({k: tuple(v) for k, v in forward_fields.items()}),
        marker_fields=MappingProxyType({k: tuple(v) for k, v in marker_fields.items()}),
        many_to_many_fields=MappingProxyType({k: tuple(v) for k, v in many_to_many_fields.items()}),
        child_links=MappingProxyType({k: tuple(v) for k, v in child_links.items()}),
        recursive_links=MappingProxyType({k: tuple(v) for k, v in recursive_links.items()}),
        unqueried_children=frozenset(unqueried_children),
        model_order=_model_order(leads_to),
        org_defaults=MappingProxyType(org_default_plan),
    )


def _model_order(leads_to: Mapping[str, set[str]]) -> tuple[str, ...]:
    """Every model of the walk, each before the models it leads to wherever there is no cycle.

    Reverse depth-first post-order from the start models. A walk pass in this order reaches
    each model's rows before the model's turn, so it queries the model once per pass; only a
    reference back to an earlier model (a subflow, the agent a voice settings row extends) waits for
    the next pass.
    """
    visited: set[str] = set()
    post_order: list[str] = []

    def visit(model: str) -> None:
        visited.add(model)
        for target in sorted(leads_to.get(model, ())):
            if target not in visited:
                visit(target)
        post_order.append(model)

    every_model = set(leads_to).union(*leads_to.values())
    for model in [*run_start_models().values(), *sorted(every_model)]:
        if model not in visited:
            visit(model)
    return tuple(reversed(post_order))


@cache
def _code_holder_plan() -> tuple[_CodeHolder, ...]:
    """Every model with a followed reference to `PythonCode`, and the root that holds it.

    A node of a flow is held by its flow; any other model holds the code itself.
    """
    slots: dict[str, list[_CodeSlot]] = defaultdict(list)
    for reference in run_references():
        if not isinstance(reference, FollowField):
            continue
        field = apps.get_model(reference.model)._meta.get_field(reference.field)
        if not field.many_to_many and field.related_model._meta.label == _PYTHON_CODE:
            slots[reference.model].append(_CodeSlot(code_attname=field.attname))
    flow_links = {
        reference.child: apps.get_model(reference.child)._meta.get_field(reference.fk).attname
        for reference in run_references()
        if isinstance(reference, FollowChildren)
        and _related_label(reference.child, reference.fk) == _GRAPH
    }
    return tuple(
        _CodeHolder(
            model=model,
            slots=tuple(model_slots),
            root=_GRAPH if model in flow_links else model,
            root_attname=flow_links.get(model, "pk"),
        )
        for model, model_slots in slots.items()
    )


def _add_code_holders(
    starts: Mapping[int, ResourceRef], used: dict[int, set[ResourceRef]]
) -> dict[int, str]:
    """Add to each code run what holds its code, and the storage its flow node's picked rows reach.

    Returns the paths of the storage folders reached on the way, by StorageFile id.
    """
    code_ids = list(starts)
    nodes_with_storage: dict[int, set[ResourceRef]] = defaultdict(set)
    for holder in _code_holder_plan():
        matches = reduce(
            or_, (Q(**{f"{slot.code_attname}__in": code_ids}) for slot in holder.slots)
        )
        columns = [slot.code_attname for slot in holder.slots]
        rows = (
            apps.get_model(holder.model)
            ._base_manager.filter(matches)
            .values("pk", holder.root_attname, *columns)
        )
        for row in rows:
            if row[holder.root_attname] is None:
                continue
            root = ResourceRef(holder.root, row[holder.root_attname])
            for slot in holder.slots:
                code_id = row[slot.code_attname]
                if code_id not in starts:
                    continue
                used[code_id].add(root)
                if (
                    holder.root == _GRAPH
                    and holder.model in _node_storage_plan().many_to_many_fields
                ):
                    nodes_with_storage[code_id].add(ResourceRef(holder.model, row["pk"]))

    storage_walk = _Walk(_node_storage_plan())
    storage_walk.run({node for nodes in nodes_with_storage.values() for node in nodes})
    for code_id, nodes in nodes_with_storage.items():
        for node in nodes:
            # The node itself is held by its flow, which is already counted.
            used[code_id] |= storage_walk.reachable_from(node) - {node}
    return storage_walk.folder_paths()


class _Walk:
    """One walk from many starts, recording which row led to which.

    Passes go model by model in the plan's order and query a model's newly reached rows
    together, so the number of queries depends on the table and on how often references
    lead back to an earlier model, never on how many rows there are. A row's markers
    are read in the same query as its other fields, and the names found are looked up once
    the passes reach nothing more: one query for every name of every row. Whether a row
    uses its organization's default model, and its organization, are read in that same
    query too; the defaults are looked up at the same point as the names, in one query for
    every organization with such a row, and in none when no reached row uses a default.
    """

    def __init__(self, plan: _WalkPlan) -> None:
        self._plan = plan
        self._reached: set[ResourceRef] = set()
        self._edges: dict[ResourceRef, set[ResourceRef]] = defaultdict(set)
        self._fields_read: set[ResourceRef] = set()
        self._pending: dict[str, set[int]] = defaultdict(set)
        self._marker_names: dict[ResourceRef, frozenset[str]] = {}
        # (organization id, name) -> the rows whose markers name it, not yet looked up.
        self._unresolved_markers: dict[tuple[int | None, str], set[ResourceRef]] = defaultdict(set)
        # (organization id, DefaultModels column) -> the rows that run on that default, not
        # looked up yet.
        self._unresolved_org_defaults: dict[tuple[int, str], set[ResourceRef]] = defaultdict(set)

    def run(self, starts: Iterable[ResourceRef]) -> None:
        for start in starts:
            self._reach(None, start)
        while self._pending:
            self._run_passes()
            # A config a default holds and a secret a marker reaches are rows like any
            # other: their turn comes next.
            self._resolve_org_defaults()
            self._resolve_secret_markers()

    def secret_marker_names(self, refs: Iterable[ResourceRef]) -> frozenset[str]:
        """The names the markers of `refs` name."""
        return frozenset().union(*(self._marker_names.get(ref, ()) for ref in refs))

    def _run_passes(self) -> None:
        while self._pending:
            expanded = False
            for model_label in self._plan.model_order:
                pks = self._pending.pop(model_label, None)
                if pks:
                    expanded = True
                    pks = self._close_recursive_links(model_label, pks)
                    self._follow_forward_fields(model_label, pks)
                    self._follow_many_to_many_fields(model_label, pks)
                    self._follow_children(model_label, pks)
            # Rows of a model missing from the order would wait forever; fail instead.
            if not expanded:
                raise RuntimeError(
                    f"The run-resource walk has no place for {sorted(self._pending)}."
                )

    def reachable_from(self, start: ResourceRef) -> set[ResourceRef]:
        reached = {start}
        queue = deque([start])
        while queue:
            for target in self._edges.get(queue.popleft(), ()):
                if target not in reached:
                    reached.add(target)
                    queue.append(target)
        return reached

    def folder_paths(self) -> dict[int, str]:
        storage_pks = [ref.pk for ref in self._reached if ref.model_label == _STORAGE_FILE]
        if not storage_pks:
            return {}
        rows = (
            apps.get_model(_STORAGE_FILE)
            ._base_manager.filter(pk__in=storage_pks, item_type=_FOLDER)
            .values_list("pk", "path")
        )
        return dict(rows)

    def _reach(self, source: ResourceRef | None, target: ResourceRef) -> None:
        if source is not None:
            self._edges[source].add(target)
        if target not in self._reached:
            self._reached.add(target)
            self._pending[target.model_label].add(target.pk)

    def _follow_forward_fields(self, model_label: str, pks: set[int]) -> None:
        columns = _RowColumns.of(self._plan, model_label)
        if not columns:
            return
        unread = [pk for pk in pks if ResourceRef(model_label, pk) not in self._fields_read]
        if not unread:
            return
        rows = (
            apps.get_model(model_label)
            ._base_manager.filter(pk__in=unread)
            .values_list("pk", *columns.names())
        )
        for pk, *values in rows:
            self._record_row(ResourceRef(model_label, pk), columns, values)

    def _follow_many_to_many_fields(self, model_label: str, pks: set[int]) -> None:
        for field in self._plan.many_to_many_fields.get(model_label, ()):
            rows = (
                apps.get_model(field.through_label)
                ._base_manager.filter(**{f"{field.source_attname}__in": pks})
                .values_list(field.source_attname, field.target_attname)
            )
            for source_pk, target_pk in rows:
                self._reach(
                    ResourceRef(model_label, source_pk), ResourceRef(field.target, target_pk)
                )

    def _close_recursive_links(self, model_label: str, pks: set[int]) -> set[int]:
        """Follow the model's recursive child links until they reach no new row of it.

        One query per link and level: subflows of subflows cost a query each, not a pass.
        Rows reached once are never queued again, so a cycle ends. Returns every row of
        the model found, `pks` included, for the rest of its turn.
        """
        links = self._plan.recursive_links.get(model_label)
        if not links:
            return pks
        batch, level = set(pks), set(pks)
        while level:
            for link in links:
                self._follow_child_link(model_label, link, level)
            level = self._pending.pop(model_label, set())
            batch |= level
        return batch

    def _follow_children(self, model_label: str, pks: set[int]) -> None:
        for link in self._plan.child_links.get(model_label, ()):
            self._follow_child_link(model_label, link, pks)

    def _follow_child_link(self, model_label: str, link: _ChildLink, pks: set[int]) -> None:
        # The child's own fields come in the same query, so its rows need no second read.
        columns = _RowColumns.of(self._plan, link.child)
        rows = (
            apps.get_model(link.child)
            ._default_manager.filter(**{f"{link.fk_attname}__in": pks})
            .values_list("pk", link.fk_attname, *columns.names())
        )
        for pk, parent_pk, *values in rows:
            child = ResourceRef(link.child, pk)
            self._reach(ResourceRef(model_label, parent_pk), child)
            if columns:
                self._record_row(child, columns, values)

    def _record_row(self, source: ResourceRef, columns: "_RowColumns", values: list) -> None:
        """Reach what one row's fields point at, note the names its markers give, and note
        the organization default it runs on."""
        self._fields_read.add(source)
        field_values, org_default_values, marker_values = columns.split(values)
        for field, value in zip(columns.fields, field_values, strict=True):
            if value is not None:
                self._reach(source, ResourceRef(field.target, value))
        if org_default_values:
            uses_default, organization_id = org_default_values
            if uses_default and organization_id is not None:
                self._unresolved_org_defaults[
                    (organization_id, columns.org_default.role_attname)
                ].add(source)
        if marker_values:
            organization_id, *headers = marker_values
            names = frozenset().union(*(extract_secret_marker_names(value) for value in headers))
            if names:
                self._marker_names[source] = names
                for name in names:
                    self._unresolved_markers[(organization_id, name)].add(source)

    def _resolve_org_defaults(self) -> None:
        """Reach, for each row noted since the last call that uses its organization's
        default, the config that default holds now."""
        if not self._unresolved_org_defaults:
            return
        users, self._unresolved_org_defaults = self._unresolved_org_defaults, defaultdict(set)
        targets = {
            org_default.role_attname: org_default.target
            for org_default in self._plan.org_defaults.values()
        }
        role_attnames = sorted({role_attname for _, role_attname in users})
        defaults = (
            apps.get_model(_DEFAULT_MODELS)
            ._base_manager.filter(org_id__in={organization_id for organization_id, _ in users})
            .values_list("org_id", *role_attnames)
        )
        for organization_id, *config_ids in defaults:
            for role_attname, config_id in zip(role_attnames, config_ids, strict=True):
                if config_id is None:
                    continue
                for source in users.get((organization_id, role_attname), ()):
                    self._reach(source, ResourceRef(targets[role_attname], config_id))

    def _resolve_secret_markers(self) -> None:
        """Reach, for each name noted since the last call, the live secret a run resolves it to."""
        if not self._unresolved_markers:
            return
        unresolved, self._unresolved_markers = self._unresolved_markers, defaultdict(set)
        names_by_organization: dict[int | None, set[str]] = defaultdict(set)
        for organization_id, name in unresolved:
            names_by_organization[organization_id].add(name)
        # The default manager, as the resolver reads: binned and system secrets never resolve.
        secrets = (
            apps.get_model(_SECRET)
            ._default_manager.filter(
                reduce(
                    or_,
                    (
                        Q(org_id=organization_id, name__in=names)
                        for organization_id, names in names_by_organization.items()
                    ),
                )
            )
            .values_list("pk", "org_id", "name")
        )
        for pk, organization_id, name in secrets:
            for source in unresolved.get((organization_id, name), ()):
                self._reach(source, ResourceRef(_SECRET, pk))


@dataclass(frozen=True)
class _RowColumns:
    """The columns `_Walk._record_row` reads from one row of a model, in this order: the
    fields to follow; the default flag and the organization, when the model can use its
    organization's default; the markers' organization and header fields."""

    fields: tuple[_ForwardField, ...]
    org_default: _OrgDefault | None
    markers: tuple[str, ...]

    @classmethod
    def of(cls, plan: _WalkPlan, model_label: str) -> "_RowColumns":
        return cls(
            fields=plan.forward_fields.get(model_label, ()),
            org_default=plan.org_defaults.get(model_label),
            markers=plan.marker_fields.get(model_label, ()),
        )

    def __bool__(self) -> bool:
        return bool(self.fields or self.org_default or self.markers)

    def names(self) -> tuple[str, ...]:
        org_default_columns = (
            (_USE_DEFAULT_FLAG, self.org_default.org_lookup) if self.org_default else ()
        )
        marker_columns = (_ORGANIZATION_COLUMN, *self.markers) if self.markers else ()
        return (
            *(field.attname for field in self.fields),
            *org_default_columns,
            *marker_columns,
        )

    def split(self, values: list) -> tuple[list, list, list]:
        """Split a row's values into those of the fields, the default and the markers."""
        fields_end = len(self.fields)
        org_default_end = fields_end + (2 if self.org_default else 0)
        return values[:fields_end], values[fields_end:org_default_end], values[org_default_end:]
