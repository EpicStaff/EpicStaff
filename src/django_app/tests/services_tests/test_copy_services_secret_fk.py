"""A copied flow's Telegram trigger and a copied MCP tool keep pointing at the
source's stored secret, so the copy authenticates without re-entering it."""

import pytest

from tables.models import Secret
from tables.models.graph_models import Graph, TelegramTriggerNode
from tables.models.mcp_models import McpTool
from rbac.models import Organization
from tables.services.copy_services.graph_copy_service import GraphCopyService
from tables.services.copy_services.mcp_tool_copy_service import McpToolCopyService
from tables.services.secrets import secret_encryption


@pytest.fixture
def org(db):
    return Organization.objects.create(name="Org CopyServices")


@pytest.fixture
def secret(org):
    s = Secret(org=org, name="copy-service-test-key")
    secret_encryption.encrypt(text="sk-copy-me").write_to(s)
    s.save()
    return s


@pytest.mark.django_db
def test_copied_flow_telegram_trigger_keeps_the_secret(org, secret):
    graph = Graph.objects.create(name="source-graph", org=org)
    node = TelegramTriggerNode.objects.create(
        graph=graph, node_name="original", telegram_bot_api_key_secret=secret
    )

    new_graph = GraphCopyService().copy(graph, org_id=org.id).instance

    copied = TelegramTriggerNode.objects.get(graph=new_graph)
    assert copied.id != node.id
    assert copied.telegram_bot_api_key_secret_id == secret.id


@pytest.mark.django_db
def test_copied_mcp_tool_keeps_the_secret(org, secret):
    tool = McpTool.objects.create(
        org=org,
        name="original-tool",
        transport="https://example.com/sse",
        tool_name="search",
        auth_secret=secret,
    )

    copied = McpToolCopyService().copy(tool).instance

    assert copied.id != tool.id
    assert copied.auth_secret_id == secret.id
