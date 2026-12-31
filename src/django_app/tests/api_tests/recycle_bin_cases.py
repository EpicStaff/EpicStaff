"""The resources every recycle bin holds, as test cases: how to make one and where its API lives."""

from collections.abc import Callable
from dataclasses import dataclass

from agents.models import AgentDefinition, Surface, SurfacePythonTool
from agents.models.surface_models import ToolMode
from ai_models.models import DecisionConfig, EmbeddingConfig, LLMConfig
from django.db.models import Model
from rbac.models import Organization
from rbac.models.enums import ResourceType
from knowledge.models import DocumentContent, DocumentMetadata, SourceCollection
from tables.models import (
    Graph,
    KeyValueTable,
    KeyValueTableEntry,
    PythonCode,
    TaskNode,
    WebhookTrigger,
)
from realtime.models import (
    ElevenLabsRealtimeConfig,
    GeminiRealtimeConfig,
    OpenAIRealtimeConfig,
    RealtimeChannel,
)
from tables.graph_versioning.services import GraphVersioningService
from tables.services.recycle_bin.registry import bin_resources
from tables.services.secrets.secret_service import secret_service
from tests import sandbox_fake
from tests.knowledge_content import stored_document_content
from tools.models import McpTool, PythonCodeTool

FLOWS_URL = "/api/graphs/"
PYTHON_TOOLS_URL = "/api/python-code-tool/"
AGENTS_URL = "/api/agent-definitions/"
SURFACES_URL = "/api/surfaces/"
KEY_VALUE_TABLES_URL = "/api/key-value-tables/"
FLOW_VERSIONS_BIN_URL = "/api/flow-versions-bin/"
FLOW_VERSIONS_URL = "/api/graph-versions/"


def make_flow(org: Organization, name: str) -> Model:
    return Graph.objects.create(org=org, name=name)


def make_flow_version(org: Organization, name: str) -> Model:
    flow = Graph.objects.create(org=org, name=f"{name} flow")
    return GraphVersioningService().save_version(flow, name=name)


def make_venv(org: Organization, name: str) -> Model:
    # The venv itself is in the sandbox: the case's stand-in (`needs_sandbox`) holds it.
    return sandbox_fake.active.add_venv(org, name)


def make_python_tool(org: Organization, name: str) -> Model:
    code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
    return PythonCodeTool.objects.create(name=name, description="d", python_code=code, org=org)


def make_mcp_tool(org: Organization, name: str) -> Model:
    return McpTool.objects.create(name=name, org=org, transport="https://example.com/mcp", tool_name="some_tool")


def make_agent(org: Organization, name: str) -> Model:
    return AgentDefinition.objects.create(org=org, name=name, instruction_list=[{"name": "Instruction_1.md", "content": "Do things."}])


def make_surface(org: Organization, name: str) -> Model:
    return Surface.objects.create(org=org, name=name)


def make_key_value_table(org: Organization, name: str) -> Model:
    return KeyValueTable.objects.create(org=org, name=name)


def make_secret(org: Organization, name: str) -> Model:
    return secret_service.create(text="value", org=org, name=name)


def make_realtime_channel(org: Organization, name: str) -> Model:
    return RealtimeChannel.objects.create(org=org, name=name)


def make_llm_config(org: Organization, name: str) -> Model:
    return LLMConfig.objects.create(org=org, custom_name=name)


def make_embedding_config(org: Organization, name: str) -> Model:
    return EmbeddingConfig.objects.create(org=org, custom_name=name)


def make_decision_config(org: Organization, name: str) -> Model:
    return DecisionConfig.objects.create(org=org, custom_name=name, provider="llm")


def make_openai_realtime_config(org: Organization, name: str) -> Model:
    return OpenAIRealtimeConfig.objects.create(org=org, custom_name=name)


def make_elevenlabs_realtime_config(org: Organization, name: str) -> Model:
    return ElevenLabsRealtimeConfig.objects.create(org=org, custom_name=name)


def make_gemini_realtime_config(org: Organization, name: str) -> Model:
    return GeminiRealtimeConfig.objects.create(org=org, custom_name=name)


def make_webhook_trigger(org: Organization, name: str) -> Model:
    # The ORM skips the path validator, and every test here uses its own name.
    return WebhookTrigger.objects.create(org=org, path=name)


def make_collection(org: Organization, name: str) -> Model:
    return SourceCollection.objects.create(org=org, collection_name=name)


def add_flow_contents(flow: Graph) -> None:
    TaskNode.objects.create(graph=flow, node_name=f"{flow.name} task")


def add_agent_contents(agent: AgentDefinition) -> None:
    Surface.objects.create(org=agent.org, name=f"{agent.name} surface", owner_agent=agent)


def add_surface_contents(surface: Surface) -> None:
    tool = make_python_tool(surface.org, f"{surface.name} tool")
    SurfacePythonTool.objects.create(surface=surface, python_tool=tool, mode=ToolMode.ALLOW)


def add_key_value_table_contents(table: KeyValueTable) -> None:
    KeyValueTableEntry.objects.create(table=table, key="inside", value="x")


def add_collection_contents(collection: SourceCollection) -> None:
    DocumentMetadata.objects.create(
        source_collection=collection,
        document_content=stored_document_content(b"inside"),
        file_name="inside.txt",
        file_type="txt",
        file_size=6,
    )


@dataclass(frozen=True)
class BinCase:
    key: str
    # Where the bin actions live: `recycle-bin/`, `<pk>/restore/`, `<pk>/purge/`.
    url: str
    delete_status: int
    make: Callable[[Organization, str], Model]
    # Where a row is read and deleted, when that isn't `url`: a flow version's bin
    # actions have a viewset of their own, as `graph-versions/<pk>/restore/` rolls back.
    # Read it through `rows_url`.
    separate_rows_url: str | None = None
    # What used the item is connected again on restore: it kept its links in the bin.
    links_restored: bool = False
    # Gives a row something its restore brings back (its contents_total); None for a
    # resource with nothing inside.
    add_contents: Callable[[Model], None] | None = None
    # The item lives in the sandbox: tests of this case answer its calls from a stand-in
    # (the `sandbox_for_bin_case` fixture).
    needs_sandbox: bool = False

    @property
    def rows_url(self) -> str:
        """Where a row is read and deleted: `separate_rows_url`, else the bin's `url`."""
        return self.separate_rows_url or self.url

    @property
    def model(self) -> type[Model]:
        return bin_resources()[self.key].model

    @property
    def resource_type(self) -> ResourceType:
        return bin_resources()[self.key].resource_type


# The AI model configurations: their rows keep every link while they are in the bin.
MODEL_CONFIG_CASES = [
    BinCase("llm_config", "/api/llm-configs/", 204, make_llm_config, links_restored=True),
    BinCase("embedding_config", "/api/embedding-configs/", 204, make_embedding_config, links_restored=True),
    BinCase("decision_config", "/api/decision-configs/", 204, make_decision_config, links_restored=True),
    BinCase("openai_realtime_config", "/api/openai-realtime-configs/", 204, make_openai_realtime_config, links_restored=True),
    BinCase(
        "elevenlabs_realtime_config", "/api/elevenlabs-realtime-configs/", 204, make_elevenlabs_realtime_config, links_restored=True
    ),
    BinCase("gemini_realtime_config", "/api/gemini-realtime-configs/", 204, make_gemini_realtime_config, links_restored=True),
]

CASES = [
    BinCase("flow", FLOWS_URL, 204, make_flow, add_contents=add_flow_contents),
    BinCase("flow_version", FLOW_VERSIONS_BIN_URL, 204, make_flow_version, separate_rows_url=FLOW_VERSIONS_URL),
    BinCase("python_tool", PYTHON_TOOLS_URL, 204, make_python_tool),
    BinCase("mcp_tool", "/api/mcp-tools/", 204, make_mcp_tool),
    BinCase("venv", "/api/venvs/", 204, make_venv, links_restored=True, needs_sandbox=True),
    BinCase("agent", AGENTS_URL, 204, make_agent, add_contents=add_agent_contents),
    BinCase("surface", SURFACES_URL, 204, make_surface, add_contents=add_surface_contents),
    BinCase("collection", "/api/source-collections/", 200, make_collection, add_contents=add_collection_contents),
    BinCase("key_value_table", KEY_VALUE_TABLES_URL, 204, make_key_value_table, add_contents=add_key_value_table_contents),
    BinCase("secret", "/api/secrets/", 204, make_secret, links_restored=True),
    BinCase("realtime_channel", "/api/realtime-channels/", 204, make_realtime_channel, links_restored=True),
    BinCase("webhook_trigger", "/api/webhook-triggers/", 204, make_webhook_trigger, links_restored=True),
    *MODEL_CONFIG_CASES,
]
