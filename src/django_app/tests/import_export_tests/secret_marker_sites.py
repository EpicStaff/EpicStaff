"""The places of an export file whose text may hold an `epicstaff_secret(<name>)` marker.

Shared by the tests of what an import does with the names and of who may import them.
Every `MarkerSite` builds a flow file whose only secret is the marker of `MARKED_NAME`;
the entity holding it is in the flow itself or beside it, as an export writes it.
"""

from collections.abc import Callable
from dataclasses import dataclass

import pytest
from django.urls import reverse

from agents.models import (
    AgentDefinition,
    AgentInlineSurface,
    AgentInlineSurfacePythonTool,
    InlineSurface,
    InlineSurfacePythonTool,
    Surface,
    SurfacePythonTool,
)
from ai_models.models import (
    DecisionConfig,
    EmbeddingConfig,
    EmbeddingModel,
    LLMConfig,
    LLMModel,
    Provider,
)
from import_export.enums import EntityType
from import_export.registry import entity_registry
from import_export.services.export_service import ExportService
from rbac.models.enums import Permission, ResourceType
from tables.import_export.services.partial_export_service import (
    GraphPartialExportService,
    NodeRef,
)
from tables.models import AgentNode, Graph, PythonCode, Secret, TaskNode
from tables.services.secrets import secret_service
from tests.ai_models_tests.factories import make_connection_field, patch_connection_field
from tests.helpers import UNRESTRICTED_EXPORT_POLICY, data_to_json_file
from tools.models import PythonCodeTool

MARKED_NAME = "MARKED_KEY"
MARKER = f"epicstaff_secret({MARKED_NAME})"

HEADERS = {"Authorization": f"Bearer {MARKER}", "X-Trace": "plain"}
BEDROCK_CONNECTION = {"aws_access_key_id": MARKER, "aws_region_name": "eu-west-1"}
DECISION_CONNECTION = {"access_key": MARKER}
TOOL_SETTINGS = {"db_uri": MARKER}

SECRETS_USE = Permission.READ | Permission.USE
SECRETS_USE_CREATE = Permission.READ | Permission.USE | Permission.CREATE
SECRETS_READ_CREATE = Permission.READ | Permission.CREATE


# ── files ────────────────────────────────────────────────────────────────────


def export_flow(graph: Graph) -> dict:
    return _export(EntityType.GRAPH, graph)


def _export(entity_type: EntityType, instance) -> dict:
    return (
        ExportService(entity_registry)
        .export_entities(
            entity_type, [instance.pk], org_id=instance.org_id, policy=UNRESTRICTED_EXPORT_POLICY
        )
        .data
    )


def _flow_file_with(entity_type: EntityType, instance) -> dict:
    """A flow file carrying `instance` and its dependencies beside a flow of its organization."""
    flow = Graph.objects.create(name="Marked flow", org_id=instance.org_id)
    return {**_export(entity_type, instance), **export_flow(flow)}


def _llm_config(org, **fields) -> LLMConfig:
    model = LLMModel.objects.create(
        name="marked-model",
        llm_provider=Provider.objects.get_or_create(name="bedrock")[0],
        is_custom=True,
        org=org,
    )
    return LLMConfig.objects.create(custom_name="Marked LLM", model=model, org=org, **fields)


def _embedding_config(org, **fields) -> EmbeddingConfig:
    model = EmbeddingModel.objects.create(
        name="marked-embedder",
        embedding_provider=Provider.objects.get_or_create(name="openai")[0],
        is_custom=True,
        org=org,
    )
    return EmbeddingConfig.objects.create(
        custom_name="Marked embedding", model=model, org=org, **fields
    )


def _decision_config(org, **fields) -> DecisionConfig:
    return DecisionConfig.objects.create(
        custom_name="Marked decider",
        provider="typesafe",
        model_name="typesafe/jev-1.14.0",
        org=org,
        **fields,
    )


def _tool_connection(org, settings: dict) -> dict:
    tool = PythonCodeTool.objects.create(
        name="Marked tool",
        description="reads a database",
        python_code=PythonCode.objects.create(code="def main(): pass"),
        org=org,
    )
    return {"python_tool": tool, "mode": "allow", "name": "production_db", "settings": settings}


def _surface(org, *, owner_agent=None) -> Surface:
    surface = Surface.objects.create(org=org, name="Marked surface", owner_agent=owner_agent)
    surface.python_tools.create(**_tool_connection(org, TOOL_SETTINGS))
    return surface


def _agent_owning_a_surface(org) -> AgentDefinition:
    agent = AgentDefinition.objects.create(org=org, name="Marked agent")
    _surface(org, owner_agent=agent)
    return agent


def agent_node(
    org, *, inline_settings: dict | None = None, llm_headers: dict | None = None
) -> AgentNode:
    """An agent node whose inline surface connects a tool, and whose agent has its own config."""
    agent = AgentDefinition.objects.create(
        org=org, name="Marked agent", llm_config=_llm_config(org, extra_headers=llm_headers or {})
    )
    node = AgentNode.objects.create(
        graph=Graph.objects.create(name="Marked flow", org=org),
        node_name="Marked agent node",
        agent_definition=agent,
    )
    AgentInlineSurfacePythonTool.objects.create(
        agent_inline_surface=AgentInlineSurface.objects.create(agent_node=node),
        **_tool_connection(org, inline_settings or {}),
    )
    return node


def _task_node(org) -> TaskNode:
    node = TaskNode.objects.create(
        graph=Graph.objects.create(name="Marked flow", org=org),
        node_name="Marked task node",
        agent_definition=AgentDefinition.objects.create(org=org, name="Marked agent"),
    )
    InlineSurfacePythonTool.objects.create(
        inline_surface=InlineSurface.objects.create(task_node=node),
        **_tool_connection(org, TOOL_SETTINGS),
    )
    return node


def copied_nodes_file(node: AgentNode) -> dict:
    """`node` with its dependencies, as copying it in the flow editor writes it."""
    result = GraphPartialExportService(entity_registry).export(
        [NodeRef(entity_type=EntityType.AGENT_NODE, node_id=node.id)],
        org_id=node.graph.org_id,
        policy=UNRESTRICTED_EXPORT_POLICY,
    )
    assert not result.has_errors, result.errors
    return result.data


# ── sites ────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class MarkerSite:
    """One place of a file that may hold a marker.

    Attributes:
        entity_type: The type of the entity holding it, as `missing_secrets` names it.
        owner_name: The name of that entity in the file.
        field: The field holding it, as `missing_secrets` names it.
        marked_value: What the field holds, marker included.
        file: Builds the flow file from an entity it creates in the given organization.
        stored: Reads the field from the only such entity of an organization.
    """

    id: str
    entity_type: str
    owner_name: str
    field: str
    marked_value: dict
    file: Callable[[object], dict]
    stored: Callable[[object], dict]


LLM_HEADERS_SITE = MarkerSite(
    id="llm-extra-headers",
    entity_type="LLMConfig",
    owner_name="Marked LLM",
    field="extra_headers",
    marked_value=HEADERS,
    file=lambda org: _flow_file_with(EntityType.LLM_CONFIG, _llm_config(org, extra_headers=HEADERS)),
    stored=lambda org: LLMConfig.objects.get(org=org).extra_headers,
)
LLM_CONNECTION_SITE = MarkerSite(
    id="llm-connection",
    entity_type="LLMConfig",
    owner_name="Marked LLM",
    field="connection",
    marked_value=BEDROCK_CONNECTION,
    file=lambda org: _flow_file_with(
        EntityType.LLM_CONFIG, _llm_config(org, connection=BEDROCK_CONNECTION)
    ),
    stored=lambda org: LLMConfig.objects.get(org=org).connection,
)
EMBEDDING_HEADERS_SITE = MarkerSite(
    id="embedding-extra-headers",
    entity_type="EmbeddingConfig",
    owner_name="Marked embedding",
    field="extra_headers",
    marked_value=HEADERS,
    file=lambda org: _flow_file_with(
        EntityType.EMBEDDING_CONFIG, _embedding_config(org, extra_headers=HEADERS)
    ),
    stored=lambda org: EmbeddingConfig.objects.get(org=org).extra_headers,
)
DECISION_CONNECTION_SITE = MarkerSite(
    id="decision-connection",
    entity_type="DecisionConfig",
    owner_name="Marked decider",
    field="connection",
    marked_value=DECISION_CONNECTION,
    file=lambda org: _flow_file_with(
        EntityType.DECISION_CONFIG, _decision_config(org, connection=DECISION_CONNECTION)
    ),
    stored=lambda org: DecisionConfig.objects.get(org=org).connection,
)
SHARED_SURFACE_SITE = MarkerSite(
    id="shared-surface",
    entity_type="Surface",
    owner_name="Marked surface",
    field="settings",
    marked_value=TOOL_SETTINGS,
    file=lambda org: _flow_file_with(EntityType.SURFACE, _surface(org)),
    stored=lambda org: SurfacePythonTool.objects.get(surface__org=org).settings,
)
OWNED_SURFACE_SITE = MarkerSite(
    id="agent-owned-surface",
    entity_type="Surface",
    owner_name="Marked surface",
    field="settings",
    marked_value=TOOL_SETTINGS,
    file=lambda org: _flow_file_with(EntityType.AGENT_DEFINITION, _agent_owning_a_surface(org)),
    stored=lambda org: SurfacePythonTool.objects.get(
        surface__org=org, surface__owner_agent__org=org
    ).settings,
)
AGENT_NODE_SITE = MarkerSite(
    id="agent-node-inline-surface",
    entity_type="AgentNode",
    owner_name="Marked agent node",
    field="settings",
    marked_value=TOOL_SETTINGS,
    file=lambda org: export_flow(agent_node(org, inline_settings=TOOL_SETTINGS).graph),
    stored=lambda org: AgentInlineSurfacePythonTool.objects.get(
        agent_inline_surface__agent_node__graph__org=org
    ).settings,
)
TASK_NODE_SITE = MarkerSite(
    id="task-node-inline-surface",
    entity_type="TaskNode",
    owner_name="Marked task node",
    field="settings",
    marked_value=TOOL_SETTINGS,
    file=lambda org: export_flow(_task_node(org).graph),
    stored=lambda org: InlineSurfacePythonTool.objects.get(
        inline_surface__task_node__graph__org=org
    ).settings,
)

MARKER_SITES = [
    LLM_HEADERS_SITE,
    LLM_CONNECTION_SITE,
    EMBEDDING_HEADERS_SITE,
    DECISION_CONNECTION_SITE,
    SHARED_SURFACE_SITE,
    OWNED_SURFACE_SITE,
    AGENT_NODE_SITE,
    TASK_NODE_SITE,
]


@pytest.fixture(params=MARKER_SITES, ids=[site.id for site in MARKER_SITES])
def site(request, monkeypatch):
    # No decision provider of the committed catalog has a secret connection field, and an
    # import drops a connection field the provider does not declare.
    patch_connection_field(monkeypatch, "typesafe", make_connection_field("access_key", secret=True))
    return request.param


# ── importers and requests ───────────────────────────────────────────────────


@pytest.fixture
def marker_importer(custom_role_member, org_client_as, acme):
    """Factory → a client of a member of Acme with `secrets_permissions` on secrets and
    everything the files of the sites need besides, less CREATE on `without_create_on`."""

    def _make(secrets_permissions, *, without_create_on: ResourceType | None = None):
        everything_else = {
            resource: Permission.CREATE | Permission.READ | Permission.UPDATE | Permission.USE
            for resource in (
                ResourceType.FLOWS,
                ResourceType.AGENTS,
                ResourceType.SURFACES,
                ResourceType.TOOLS,
                ResourceType.LLM_CONFIGS,
            )
        }
        if without_create_on is not None:
            everything_else[without_create_on] &= ~Permission.CREATE
        user = custom_role_member(
            acme, {**everything_else, ResourceType.SECRETS: secrets_permissions}, "marker-importer"
        )
        client = org_client_as(user, acme)
        client.user = user
        return client

    return _make


def _post_file(client, url: str, export_data: dict):
    return client.post(
        url,
        {"file": data_to_json_file(data=export_data, filename="export.json")},
        format="multipart",
    )


def import_flow(client, export_data: dict):
    return _post_file(client, reverse("graphs-import-entity"), export_data)


def inspect_flow(client, export_data: dict):
    return _post_file(client, reverse("graphs-inspect-import"), export_data)


def paste_nodes(client, target: Graph, export_data: dict):
    return _post_file(client, reverse("graphs-partial-import", args=[target.id]), export_data)


# ── what an import leaves behind ─────────────────────────────────────────────


def create_secret(org, name: str = MARKED_NAME) -> Secret:
    return secret_service.create(text=f"value-of-{name}", org=org, name=name)


def secret_entry(*, created=(), reused=()) -> dict:
    """The import summary's `Secret` entry listing exactly these secrets."""
    return {
        "total": len(created) + len(reused),
        "created": {
            "count": len(created),
            "items": [{"id": secret.pk, "name": secret.name} for secret in created],
        },
        "reused": {
            "count": len(reused),
            "items": [{"id": secret.pk, "name": secret.name} for secret in reused],
        },
    }


def row_counts() -> dict:
    """The rows an import of the sites' files could write, in every organization."""
    return {
        model.__name__: model.objects.count()
        for model in (
            Graph,
            AgentDefinition,
            Surface,
            PythonCodeTool,
            LLMModel,
            LLMConfig,
            EmbeddingModel,
            EmbeddingConfig,
            DecisionConfig,
            Secret,
        )
    }
