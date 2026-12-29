"""The example flows: export files kept in the project, read and validated once per process.

The folder `settings.EXAMPLE_FLOWS_DIR` holds `catalog.json` (the labels and the examples)
and one flow export file per example; its README says how to add one. Nothing about an
example is stored in the database: saving one imports an independent copy
(`save_as_flow_service`), so nothing ever points back at it.
"""

import functools
import json
import re
import uuid
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from django.conf import settings
from pydantic import BaseModel, ConfigDict
from pydantic import ValidationError as PydanticValidationError
from rest_framework.exceptions import ValidationError
from src.shared.models.decision_models import LLM_PROMPT_KIND
from tables.import_export.constants import MAIN_ENTITY_KEY
from tables.import_export.enums import EntityType, NodeType
from tables.import_export.preparation import convert_to_current_version
from tables.import_export.utils import flatten_error_detail
from tables.services.rag_registry import RAG_TYPE_REGISTRY
from tables.services.trigger_nodes import TriggerNodeInspector
from tables.validators.run_refusal_validator import assert_no_run_refusals_in_export

CATALOG_FILE_NAME = "catalog.json"

# Entity types an example file may hold. A new entity or node type is refused until someone
# decides it is safe for examples: the save binds only models, collections and labels.
_STRIPPED_ENTITY_TYPES = frozenset(
    {
        EntityType.LLM_CONFIG,
        EntityType.LLM_MODEL,
        EntityType.LLM_CONFIG_TAG,
        EntityType.LLM_MODEL_TAG,
        EntityType.EMBEDDING_CONFIG,
        EntityType.EMBEDDING_MODEL,
        EntityType.EMBEDDING_MODEL_TAG,
        EntityType.LABEL,
    }
)
_ALLOWED_FILE_KEYS = frozenset(
    {
        MAIN_ENTITY_KEY,
        "version",
        EntityType.GRAPH,
        EntityType.AGENT_DEFINITION,
        EntityType.SURFACE,
        EntityType.PYTHON_CODE_TOOL,
        EntityType.VENV,
        EntityType.WEBHOOK_TRIGGER,
        *_STRIPPED_ENTITY_TYPES,
    }
)
_ALLOWED_NODE_TYPES = frozenset(
    {
        NodeType.START_NODE,
        NodeType.END_NODE,
        NodeType.NOTE_NODE,
        NodeType.PYTHON_NODE,
        NodeType.AGENT_NODE,
        NodeType.TASK_NODE,
        NodeType.DECISION_TABLE_NODE,
        NodeType.CLASSIFICATION_DECISION_TABLE_NODE,
        NodeType.KNOWLEDGE_NODE,
        NodeType.FILE_EXTRACTOR_NODE,
        NodeType.WEBHOOK_TRIGGER_NODE,
        NodeType.SCHEDULE_TRIGGER_NODE,
    }
)
_AGENT_NODE_TYPES = (NodeType.AGENT_NODE, NodeType.TASK_NODE)
_PYTHON_CODE_FIELDS = ("python_code", "pre_python_code", "post_python_code")
# Node fields holding the id of another entry of the file. The canvas looks ids up in the
# viewer's own organization, where a file id could name an unrelated row.
_REFERENCE_FIELDS_BY_NODE_TYPE = {
    NodeType.AGENT_NODE: ("agent_definition",),
    NodeType.TASK_NODE: ("agent_definition",),
    NodeType.CLASSIFICATION_DECISION_TABLE_NODE: (
        "default_llm_config",
        "fallback_llm_config",
        "source_default_llm_config",
    ),
    NodeType.KNOWLEDGE_NODE: ("source_collection", "source_collection_name", "rag_id"),
    NodeType.WEBHOOK_TRIGGER_NODE: ("webhook_trigger",),
}

_SECRET_MARKER = "epicstaff_secret("
_SLUG_PATTERN = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
_SLUG_MAX_LENGTH = 100


class ExampleCatalogError(Exception):
    """The example folder breaks a rule: `<slug>: <reason>`, `<file name>: <reason>` or
    `catalog.json: <reason>`."""


@dataclass(frozen=True)
class CatalogLabel:
    id: int
    name: str
    color: str
    order: int


@dataclass(frozen=True)
class LlmSlot:
    """A place that needs an AI model: an agent (`kind` "agent") or a CDT node ("cdt")."""

    key: str
    kind: str
    label: str


@dataclass(frozen=True)
class KnowledgeSlot:
    key: str
    label: str
    rag_type: str


@dataclass(frozen=True)
class ExampleRequirements:
    llm_slots: tuple[LlmSlot, ...]
    knowledge_slots: tuple[KnowledgeSlot, ...]
    has_trigger_nodes: bool


@dataclass(frozen=True)
class AgentSummary:
    key: str
    name: str
    description: str
    instructions: tuple[dict, ...]
    tool_names: tuple[str, ...]
    # The canvas form nulls each node's agent; the page finds a node's agent by these.
    node_uuids: tuple[str, ...]


@dataclass(frozen=True)
class Example:
    """One example: its catalog entry, its converted file without model configs and labels,
    what saving it asks for, and its agents."""

    slug: str
    name: str
    description: str
    label_ids: tuple[int, ...]
    order: int
    envelope: dict
    requirements: ExampleRequirements
    agents: tuple[AgentSummary, ...]

    def canvas_form(self) -> dict:
        """Return the flow entry as the read-only canvas draws it.

        Every reference to another entry of the file is nulled and every list of them
        emptied, since the canvas would resolve them in the viewer's organization. A
        knowledge node keeps its `rag_type`. The author's organization id is removed.
        """
        flow = deepcopy(self.envelope[EntityType.GRAPH][0])
        flow.pop("org", None)
        flow["labels"] = []
        if "surface_list" in flow:
            flow["surface_list"] = []
        for node in flow.get("nodes", []):
            _clear_references(node)
        return flow


@dataclass(frozen=True)
class ExampleCatalog:
    examples: tuple[Example, ...]
    labels: tuple[CatalogLabel, ...]

    def get(self, slug: str) -> Example | None:
        return next((example for example in self.examples if example.slug == slug), None)


def agent_slot_key(agent_id: int) -> str:
    return f"agent:{agent_id}"


def cdt_slot_key(node: dict) -> str:
    return f"cdt:{node['uuid']}"


def knowledge_slot_key(node: dict) -> str:
    return f"knowledge:{node['uuid']}"


def get_example_catalog() -> ExampleCatalog:
    """Return the catalog of `settings.EXAMPLE_FLOWS_DIR`, loaded once per folder per process.

    Raises:
        ExampleCatalogError: The folder breaks a rule; nothing is cached, so every call
            raises again.
    """
    return _cached_catalog(Path(settings.EXAMPLE_FLOWS_DIR))


@functools.cache
def _cached_catalog(folder: Path) -> ExampleCatalog:
    return load_example_catalog(folder)


def load_example_catalog(folder: Path) -> ExampleCatalog:
    """Read and validate `folder`: its `catalog.json`, every listed file and no unlisted one.

    Reads no database. Examples come ordered by `order`, then name; labels in file order.

    Raises:
        ExampleCatalogError: At the first rule broken: the `catalog.json` rules and the
            "Rules for an example file" in tables/example_flows/README.md.
    """
    catalog_file = _read_catalog_file(folder)
    labels = _catalog_labels(catalog_file.labels)
    declared_label_ids = {label.id for label in labels}

    seen_slugs = set()
    for entry in catalog_file.examples:
        problem = _catalog_entry_problem(entry, folder, seen_slugs, declared_label_ids)
        if problem:
            raise ExampleCatalogError(f"{entry.slug}: {problem}")
        seen_slugs.add(entry.slug)

    listed_files = {entry.file for entry in catalog_file.examples}
    unlisted_files = sorted(
        path.name
        for path in folder.glob("*.json")
        if path.name != CATALOG_FILE_NAME and path.name not in listed_files
    )
    if unlisted_files:
        raise ExampleCatalogError(f"{unlisted_files[0]}: not listed in {CATALOG_FILE_NAME}.")

    examples = sorted(
        (_load_example(entry, folder) for entry in catalog_file.examples),
        key=lambda example: (example.order, example.name),
    )
    return ExampleCatalog(examples=tuple(examples), labels=tuple(labels))


class _CatalogLabelEntry(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    id: int
    name: str
    # The app's label colours.
    color: Literal["default", "purple", "blue", "green", "orange", "red"]


class _CatalogExampleEntry(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    slug: str
    file: str
    label_ids: list[int]
    order: int


class _CatalogFile(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    labels: list[_CatalogLabelEntry]
    examples: list[_CatalogExampleEntry]


def _read_catalog_file(folder: Path) -> _CatalogFile:
    try:
        return _CatalogFile.model_validate_json((folder / CATALOG_FILE_NAME).read_bytes())
    except FileNotFoundError as error:
        raise ExampleCatalogError(f"{CATALOG_FILE_NAME}: not found in {folder}.") from error
    except PydanticValidationError as error:
        reasons = "; ".join(
            f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
            if item["loc"]
            else item["msg"]
            for item in error.errors()
        )
        raise ExampleCatalogError(f"{CATALOG_FILE_NAME}: {reasons}") from error


def _catalog_labels(entries: list[_CatalogLabelEntry]) -> list[CatalogLabel]:
    labels = []
    seen_ids = set()
    for order, entry in enumerate(entries):
        if entry.id in seen_ids:
            raise ExampleCatalogError(
                f"{CATALOG_FILE_NAME}: label id {entry.id} is declared more than once."
            )
        seen_ids.add(entry.id)
        labels.append(CatalogLabel(id=entry.id, name=entry.name, color=entry.color, order=order))
    return labels


def _catalog_entry_problem(
    entry: _CatalogExampleEntry, folder: Path, seen_slugs: set[str], declared_label_ids: set[int]
) -> str | None:
    if not _SLUG_PATTERN.match(entry.slug) or len(entry.slug) > _SLUG_MAX_LENGTH:
        return (
            f"the slug must match {_SLUG_PATTERN.pattern} and be at most "
            f"{_SLUG_MAX_LENGTH} characters long."
        )
    if entry.slug in seen_slugs:
        return f"the slug is listed more than once in {CATALOG_FILE_NAME}."
    undeclared_label_ids = [
        label_id for label_id in entry.label_ids if label_id not in declared_label_ids
    ]
    if undeclared_label_ids:
        return f"label {undeclared_label_ids[0]} is not declared in {CATALOG_FILE_NAME}."
    if not (folder / entry.file).is_file():
        return f"{entry.file} does not exist."
    return None


def _load_example(entry: _CatalogExampleEntry, folder: Path) -> Example:
    try:
        data = json.loads((folder / entry.file).read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise ExampleCatalogError(
            f"{entry.slug}: {entry.file} is not valid JSON: {error}"
        ) from error
    if not isinstance(data, dict):
        raise ExampleCatalogError(f"{entry.slug}: the file must hold a JSON object.")
    if data.get(MAIN_ENTITY_KEY) != EntityType.GRAPH:
        raise ExampleCatalogError(
            f"{entry.slug}: {MAIN_ENTITY_KEY} must be {EntityType.GRAPH.value}, "
            f"not {data.get(MAIN_ENTITY_KEY)!r}."
        )
    try:
        data = convert_to_current_version(data)
    except ValidationError as error:
        raise ExampleCatalogError(f"{entry.slug}: {flatten_error_detail(error.detail)}") from error

    problem = _broken_rule(data)
    if problem:
        raise ExampleCatalogError(f"{entry.slug}: {problem}")

    # Saving binds the organization's own models and labels; a config left in the file
    # would make the import create one and replace the save's identity mapping.
    envelope = {key: value for key, value in data.items() if key not in _STRIPPED_ENTITY_TYPES}
    flow = envelope[EntityType.GRAPH][0]
    agent_entries = _agent_entries_in_use(envelope)
    return Example(
        slug=entry.slug,
        name=flow.get("name") or "",
        description=flow.get("description") or "",
        label_ids=tuple(entry.label_ids),
        order=entry.order,
        envelope=envelope,
        requirements=_requirements(envelope, agent_entries),
        agents=tuple(_agent_summary(envelope, agent_entry) for agent_entry in agent_entries),
    )


def _broken_rule(data: dict) -> str | None:
    """Return the first rule a converted file breaks, or None.

    The rules are the README's "Rules for an example file" (tables/example_flows/README.md).
    """
    flows = data.get(EntityType.GRAPH, [])
    if len(flows) != 1:
        return f"the file must hold exactly one {EntityType.GRAPH.value} entry, not {len(flows)}."
    unknown_keys = sorted(set(data) - _ALLOWED_FILE_KEYS)
    if unknown_keys:
        return f"{', '.join(unknown_keys)} cannot be part of an example."
    nodes = flows[0].get("nodes", [])
    unknown_node_types = sorted(
        {str(node.get("node_type")) for node in nodes} - _ALLOWED_NODE_TYPES
    )
    if unknown_node_types:
        return f"node type {', '.join(unknown_node_types)} cannot be part of an example."
    if _SECRET_MARKER in json.dumps(data, ensure_ascii=False):
        return f"the file holds an {_SECRET_MARKER} marker."
    for tool in data.get(EntityType.PYTHON_CODE_TOOL, []):
        # These hold the exporting organization's credentials.
        if tool.get("python_code_tool_config"):
            return f"Python tool '{tool.get('name')}' carries python_code_tool_config values."
    for surface in data.get(EntityType.SURFACE, []):
        if surface.get("knowledge"):
            return f"surface '{surface.get('name')}' links knowledge."
    for node in nodes:
        problem = _node_problem(node)
        if problem:
            return f"node '{node.get('node_name') or node.get('node_type')}' {problem}"
    try:
        assert_no_run_refusals_in_export(data)
    except ValidationError as error:
        return flatten_error_detail(error.detail)
    problem = _node_uuid_problem(nodes)
    if problem:
        return problem
    for venv in data.get(EntityType.VENV, []):
        # A custom library is a package stored on the exporting instance; no file carries it.
        if any(library.get("is_custom") for library in venv.get("libs") or []):
            return f"virtual environment '{venv.get('name')}' installs a custom library."
    return None


def _node_problem(node: dict) -> str | None:
    node_type = node.get("node_type")
    if node_type in _AGENT_NODE_TYPES and (node.get("inline_surface") or {}).get("knowledge"):
        return "links knowledge on its surface."
    if node_type == NodeType.KNOWLEDGE_NODE and node.get("rag_type") not in tuple(
        RAG_TYPE_REGISTRY
    ):
        return f"needs an index type, one of {', '.join(RAG_TYPE_REGISTRY)}."
    if node_type == NodeType.CLASSIFICATION_DECISION_TABLE_NODE and any(
        prompt.get("kind", LLM_PROMPT_KIND) != LLM_PROMPT_KIND
        for prompt in node.get("prompt_configs", [])
    ):
        return "has a prompt that does not run on an AI model (a decision model prompt)."
    return None


def _node_uuid_problem(nodes: list[dict]) -> str | None:
    """Slot keys are built from node uuids, so each must be valid and used once."""
    seen_uuids = set()
    for node in nodes:
        node_uuid = _normalized_uuid(node.get("uuid"))
        if node_uuid is None:
            return f"node '{node.get('node_name') or node.get('node_type')}' has no valid uuid."
        if node_uuid in seen_uuids:
            return f"node uuid {node_uuid} is used by more than one node."
        seen_uuids.add(node_uuid)
    return None


def _normalized_uuid(value) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return None


def _agent_entries_in_use(envelope: dict) -> list[dict]:
    """Return the AgentDefinition entries an agent or task node uses, in file order."""
    used_agent_ids = {
        node.get("agent_definition")
        for node in envelope[EntityType.GRAPH][0].get("nodes", [])
        if node.get("node_type") in _AGENT_NODE_TYPES
    }
    return [
        entry
        for entry in envelope.get(EntityType.AGENT_DEFINITION, [])
        if entry.get("id") in used_agent_ids
    ]


def _requirements(envelope: dict, agent_entries: list[dict]) -> ExampleRequirements:
    nodes = envelope[EntityType.GRAPH][0].get("nodes", [])
    agent_slots = [
        LlmSlot(key=agent_slot_key(entry["id"]), kind="agent", label=entry.get("name") or "")
        for entry in agent_entries
    ]
    cdt_slots = [
        LlmSlot(
            key=cdt_slot_key(node),
            kind="cdt",
            label=_node_label(node, "Classification Decision Table"),
        )
        for node in nodes
        if node.get("node_type") == NodeType.CLASSIFICATION_DECISION_TABLE_NODE
    ]
    knowledge_slots = [
        KnowledgeSlot(
            key=knowledge_slot_key(node),
            label=_node_label(node, "Knowledge Retriever"),
            rag_type=node["rag_type"],
        )
        for node in nodes
        if node.get("node_type") == NodeType.KNOWLEDGE_NODE
    ]
    return ExampleRequirements(
        llm_slots=(*agent_slots, *cdt_slots),
        knowledge_slots=tuple(knowledge_slots),
        has_trigger_nodes=TriggerNodeInspector.has_any_in_export(envelope),
    )


def _node_label(node: dict, unnamed_prefix: str) -> str:
    name = (node.get("node_name") or "").strip()
    return name or f"{unnamed_prefix} #{node.get('node_number')}"


def _agent_summary(envelope: dict, agent_entry: dict) -> AgentSummary:
    """Summarize an agent with plain values, so the page draws it with no id lookup.

    Tool names are those of the Python tools the agent's owned and shared surfaces link,
    once each, in file order. Node uuids are those of the agent and task nodes that run the
    agent, in file order and exactly as the file writes them.
    """
    surface_ids = {
        *agent_entry.get("owned_surfaces", []),
        *(row.get("surface_id") for row in agent_entry.get("default_surfaces", [])),
    }
    linked_tool_ids = {
        connection.get("python_tool_id")
        for surface in envelope.get(EntityType.SURFACE, [])
        if surface.get("id") in surface_ids
        for connection in (surface.get("tools") or {}).get(EntityType.PYTHON_CODE_TOOL, [])
    }
    tool_names = dict.fromkeys(
        tool.get("name")
        for tool in envelope.get(EntityType.PYTHON_CODE_TOOL, [])
        if tool.get("id") in linked_tool_ids
    )
    return AgentSummary(
        key=agent_slot_key(agent_entry["id"]),
        name=agent_entry.get("name") or "",
        description=agent_entry.get("description") or "",
        instructions=tuple(
            {"name": instruction.get("name"), "content": instruction.get("content")}
            for instruction in agent_entry.get("instruction_list") or []
        ),
        tool_names=tuple(tool_names),
        node_uuids=tuple(
            node["uuid"]
            for node in envelope[EntityType.GRAPH][0].get("nodes", [])
            if node.get("node_type") in _AGENT_NODE_TYPES
            and node.get("agent_definition") == agent_entry["id"]
        ),
    )


def _clear_references(node: dict) -> None:
    node_type = node.get("node_type")
    for field in _REFERENCE_FIELDS_BY_NODE_TYPE.get(node_type, ()):
        node[field] = None
    for field in _PYTHON_CODE_FIELDS:
        if isinstance(node.get(field), dict):
            node[field]["venv"] = None
    if node_type in _AGENT_NODE_TYPES:
        node["surface_list"] = []
        inline_surface = node.get("inline_surface")
        if isinstance(inline_surface, dict):
            inline_surface["tools"] = {
                tool_type: [] for tool_type in (inline_surface.get("tools") or {})
            }
            inline_surface["knowledge"] = []
    for prompt in node.get("prompt_configs", []):
        prompt["llm_config"] = None
        prompt["decision_config"] = None
