from __future__ import annotations

import re
from collections import defaultdict
from typing import Self

from app.exceptions import AgentServiceError, DuplicateToolNameError
from app.knowledge.events import KnowledgeEventSink
from app.sandbox.client import SandboxClient
from app.tools.executors.knowledge_search import (
    GraphKnowledgeSearchExecutor,
    KnowledgeSearchExecutor,
)
from app.tools.executors.mcp_tool import McpToolExecutor
from app.tools.executors.python_code import PythonCodeToolExecutor
from app.tools.mcp.gateway import McpToolGateway
from app.tools.mcp.schema_sanitizer import strip_control_chars
from app.tools.registry import ToolRegistry, ToolSpec
from app.tools.system_registry import SystemToolRegistry, get_system_registry
from shared.knowledge.client import KnowledgeClient
from shared.knowledge.target import KnowledgeSearchTarget
from shared.models.agent_service import CollectionSpec, SearchConfigEntry
from shared.models.knowledge import GraphRagSearchConfig
from shared.models.storage_scope import StorageCredentials
from shared.models.tools import McpToolData, PythonCodeToolData

_INVALID_TOOL_NAME_CHARS = re.compile(r"[^A-Za-z0-9_-]")
_WHITESPACE_CONTROL_CHARS_RE = re.compile(r"[\n\t]")

_QUERY_ONLY_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {
            "type": "string",
            "description": "Natural-language search query.",
        }
    },
    "required": ["query"],
}


def _clean_collection_text(text: str) -> str:
    """Turn newlines and tabs into spaces, drop other C0 control chars, trim.

    Applied to the user-chosen collection name and description before either is
    put into a tool description the model reads.

    The name is cleaned only here, never on save: it is unique per organization,
    and rewriting stored names could make two of them equal.
    """
    return strip_control_chars(_WHITESPACE_CONTROL_CHARS_RE.sub(" ", text)).strip()


def _with_collection_description(description: str, collection: CollectionSpec) -> str:
    # Django cleans on save the same way; this covers rows stored before that.
    extra = _clean_collection_text(collection.description or "")
    return f"{description} {extra}" if extra else description


def _graph_schema(methods: list[str], default_method: str) -> dict:
    return {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Natural-language search query.",
            },
            "search_method": {
                "type": "string",
                "enum": methods,
                "default": default_method,
                "description": (
                    "basic = broad synthesis across documents; local = entity/relationship-focused"
                ),
            },
        },
        "required": ["query"],
    }


def sanitize_tool_name(name: str) -> str:
    """Coerce a tool name to the LLM function-name pattern ^[A-Za-z0-9_-]{1,64}$."""
    cleaned = _INVALID_TOOL_NAME_CHARS.sub("_", name).strip("_")[:64]
    return cleaned or "tool"


def _search_method(config: GraphRagSearchConfig) -> str:
    """Extract search_method discriminator value from a GraphRagSearchConfig."""
    return config.search_params.search_method


class ToolRegistryBuilder:
    """Fluent builder that assembles a ``ToolRegistry`` for one agent run.

    Tool names are sanitized to the LLM-valid pattern ``^[A-Za-z0-9_-]{1,64}$``
    before being registered or exposed to the model.  Names must be unique across
    system and user tools; duplicates (including two names that collide after
    sanitisation) raise ``DuplicateToolNameError`` — except for MCP tools, which
    fall back to another free name (see ``add_mcp_tool``).

    Method signatures
    -----------------
    ``add_python_code_tool(data: PythonCodeToolData)``
        Name, description, and args_schema are taken from ``data`` directly.

    ``add_mcp_tool(data: McpToolData, *, name: str, description: str, args_schema: dict)``
        ``McpToolData`` carries transport/auth config; name, description,
        and args_schema must be supplied by the caller (``AgentResolver``
        derives them from the tool pool entry metadata). A taken name falls
        back to the tool's EpicStaff name, then to a numbered one.

    ``add_knowledge_tools(collection: CollectionSpec)``
        Registers one naive tool per naive entry (suffix ``_naive``) and one
        graph tool per unique graph rag_id (suffix ``_graph``).  Graph entries
        with the same rag_id are merged into a single tool with a
        ``search_method`` enum parameter.  If a candidate name is already
        taken, ``_{rag_id}`` is appended to disambiguate.
    """

    def __init__(
        self,
        sandbox: SandboxClient,
        mcp_gateway: McpToolGateway | None = None,
        knowledge_client: KnowledgeClient | None = None,
        knowledge_sink: KnowledgeEventSink | None = None,
        *,
        org_id: int | None = None,
        session_id: int | None = None,
    ) -> None:
        self._sandbox = sandbox
        self._mcp_gateway = mcp_gateway
        self._knowledge_client = knowledge_client
        self._knowledge_sink = knowledge_sink
        # Knowledge searches are charged to the run's organisation and session.
        self._org_id = org_id
        self._session_id = session_id
        self._registry = ToolRegistry()
        self._names: set[str] = set()
        self._built = False

    def _check_built(self) -> None:
        if self._built:
            raise RuntimeError("ToolRegistryBuilder is single-use")

    def _add_name(self, name: str) -> None:
        if name in self._names:
            raise DuplicateToolNameError(f"Tool name '{name}' is already registered")
        self._names.add(name)

    def add_system_tools(self, registry: SystemToolRegistry | None = None) -> Self:
        self._check_built()
        source = registry if registry is not None else get_system_registry()

        for entry in source.entries():
            clean_name = sanitize_tool_name(entry.name)
            self._add_name(clean_name)
            spec = ToolSpec(
                name=clean_name,
                description=entry.description,
                parameters_schema=entry.parameters_schema,
            )
            self._registry.register(spec, entry.executor)

        return self

    def add_python_code_tool(
        self, data: PythonCodeToolData, storage_credentials: StorageCredentials | None = None
    ) -> Self:
        """Register a python-code tool. Name, description, and schema come from ``data``.

        ``storage_credentials`` is the node's account: only a tool minted for it (one
        with a ``storage_access_key``) runs with it; any other tool gets no storage.
        """
        self._check_built()
        clean_name = sanitize_tool_name(data.name)
        self._add_name(clean_name)
        spec = ToolSpec(
            name=clean_name,
            description=data.description,
            parameters_schema=data.args_schema.model_dump(),
        )
        executor = PythonCodeToolExecutor(
            self._sandbox,
            data,
            storage_credentials=(
                storage_credentials if data.python_code.storage_access_key is not None else None
            ),
        )
        self._registry.register(spec, executor)
        return self

    def add_mcp_tool(
        self,
        data: McpToolData,
        *,
        name: str,
        description: str,
        args_schema: dict,
    ) -> Self:
        """Register an MCP tool.

        ``McpToolData`` carries transport/auth config; ``name``, ``description``,
        and ``args_schema`` must be supplied by the caller.

        Two MCP servers may expose a tool under the same name. The model sees
        ``name`` while it is free, else the tool's EpicStaff name (``data.name``),
        else that name numbered until free. The server is always called with
        ``data.tool_name``, so the call is unaffected.
        """
        self._check_built()
        clean_name = self._free_mcp_tool_name(name, data.name)
        self._add_name(clean_name)
        spec = ToolSpec(
            name=clean_name,
            description=description,
            parameters_schema=args_schema,
        )
        if self._mcp_gateway is None:
            raise AgentServiceError("McpToolGateway is not configured — cannot register MCP tools")

        executor = McpToolExecutor(self._mcp_gateway, data, name)
        self._registry.register(spec, executor)
        return self

    def _free_mcp_tool_name(self, server_name: str, epicstaff_name: str | None) -> str:
        candidates = [sanitize_tool_name(server_name)]
        if epicstaff_name:
            candidates.append(sanitize_tool_name(epicstaff_name))
        for candidate in candidates:
            if candidate not in self._names:
                return candidate
        base, number = candidates[-1], 2
        while True:
            suffix = f"_{number}"
            candidate = base[: 64 - len(suffix)].rstrip("_") + suffix
            if candidate not in self._names:
                return candidate
            number += 1

    def add_knowledge_tools(self, collection: CollectionSpec) -> Self:
        """Register knowledge tools for ``collection``.

        Naive entries each become one tool (suffix ``_naive``).
        Graph entries are grouped by ``rag_id``; each group produces one tool
        (suffix ``_graph``) with a ``search_method`` enum param.

        Naming
        ------
        Base: ``search_{collection.name}`` sanitized, truncated so suffix fits
        within 64 chars total.  If the candidate name is taken, ``_{rag_id}``
        is appended.
        """
        self._check_built()

        if self._knowledge_client is None:
            raise AgentServiceError(
                "KnowledgeClient is not configured — cannot register knowledge tools"
            )

        naive_entries = [e for e in collection.search_configs if e.rag_type == "naive"]
        graph_groups = self._group_graph_entries(collection.search_configs)

        for entry in naive_entries:
            self._register_naive_tool(collection, entry)

        for rag_id, entries in graph_groups.items():
            self._register_graph_tool(collection, rag_id, entries)

        return self

    def _register_naive_tool(
        self,
        collection: CollectionSpec,
        entry: SearchConfigEntry,
    ) -> None:
        suffix = "_naive"
        candidate = self._make_candidate(collection.name, suffix, entry.rag_id)
        description = (
            f"Fast semantic chunk search over '{_clean_collection_text(collection.name)}'. "
            "Best for direct factual lookups; returns most relevant passages."
        )

        description = _with_collection_description(description, collection)

        target = KnowledgeSearchTarget(
            collection_id=collection.collection_id,
            rag_id=entry.rag_id,
            rag_type=entry.rag_type,
            search_config=entry.search_config,
            embedder_api_key=entry.embedder.config.api_key,
            embedder_extra_headers=entry.embedder.config.extra_headers,
            embedder_connection=entry.embedder.config.connection,
            embedder_parameters=entry.embedder.config.parameters,
            embedder_main_secret_argument=entry.embedder.config.main_secret_argument,
            org_id=self._org_id,
            session_id=self._session_id,
        )
        spec = ToolSpec(
            name=candidate,
            description=description,
            parameters_schema=_QUERY_ONLY_SCHEMA,
        )
        executor = KnowledgeSearchExecutor(self._knowledge_client, target, self._knowledge_sink)  # type: ignore[arg-type]
        self._registry.register(spec, executor)

        if self._knowledge_sink is not None:
            self._knowledge_sink.register_knowledge_tool(candidate)

    def _register_graph_tool(
        self,
        collection: CollectionSpec,
        rag_id: int,
        entries: list[SearchConfigEntry],
    ) -> None:
        suffix = "_graph"
        candidate = self._make_candidate(collection.name, suffix, rag_id)

        targets: dict[str, KnowledgeSearchTarget] = {}

        for entry in entries:
            assert isinstance(entry.search_config, GraphRagSearchConfig)
            method = _search_method(entry.search_config)
            targets[method] = KnowledgeSearchTarget(
                collection_id=collection.collection_id,
                rag_id=entry.rag_id,
                rag_type=entry.rag_type,
                search_config=entry.search_config,
                embedder_api_key=entry.embedder.config.api_key,
                llm_api_key=entry.llm.config.api_key if entry.llm else None,
                embedder_extra_headers=entry.embedder.config.extra_headers,
                llm_extra_headers=entry.llm.config.extra_headers if entry.llm else None,
                embedder_connection=entry.embedder.config.connection,
                llm_connection=entry.llm.config.connection if entry.llm else None,
                embedder_parameters=entry.embedder.config.parameters,
                llm_parameters=entry.llm.config.parameters if entry.llm else None,
                embedder_main_secret_argument=entry.embedder.config.main_secret_argument,
                llm_main_secret_argument=(
                    entry.llm.config.main_secret_argument if entry.llm else "api_key"
                ),
                org_id=self._org_id,
                session_id=self._session_id,
            )

        methods = sorted(targets.keys())
        default_method = "basic" if "basic" in targets else methods[0]

        description = (
            f"Knowledge-graph search over '{_clean_collection_text(collection.name)}'. "
            "Slower than semantic search; choose search_method: "
            "'basic' for broad questions needing synthesis across many documents, "
            "'local' for questions about specific entities and their relationships."
        )

        description = _with_collection_description(description, collection)

        schema = _graph_schema(methods, default_method)
        spec = ToolSpec(name=candidate, description=description, parameters_schema=schema)
        executor = GraphKnowledgeSearchExecutor(
            self._knowledge_client, targets, default_method, self._knowledge_sink
        )  # type: ignore[arg-type]
        self._registry.register(spec, executor)

        if self._knowledge_sink is not None:
            self._knowledge_sink.register_knowledge_tool(candidate)

    def _make_candidate(self, collection_name: str, suffix: str, rag_id: int) -> str:
        max_base_len = 64 - len(suffix)
        raw_base = sanitize_tool_name(f"search_{collection_name}")
        base = raw_base[:max_base_len].rstrip("_")
        candidate = base + suffix

        if candidate in self._names:
            candidate = f"{candidate}_{rag_id}"

        self._add_name(candidate)
        return candidate

    @staticmethod
    def _group_graph_entries(
        entries: list[SearchConfigEntry],
    ) -> dict[int, list[SearchConfigEntry]]:
        groups: dict[int, list[SearchConfigEntry]] = defaultdict(list)

        for entry in entries:
            if entry.rag_type == "graph":
                groups[entry.rag_id].append(entry)

        return dict(groups)

    def build(self) -> ToolRegistry:
        self._check_built()
        self._built = True
        return self._registry
