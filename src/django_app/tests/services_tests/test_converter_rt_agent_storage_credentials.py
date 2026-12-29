"""Temporary storage credentials for a realtime (voice) chat.

Converting a realtime chat for the realtime service mints one service account for
the whole chat when the agent's surface holds a tool and grants it files, and none otherwise.
The surface is built for real; only the storage backend's admin API is faked.
"""

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from agents.models import AgentDefinition, Surface
from agents.models.agent_models import AgentDefaultSurface, SurfacePlace
from agents.models.surface_models import SurfacePythonTool, SurfaceStorageItem, ToolMode
from rbac.models import Organization
from storage_credentials.models import TemporaryStorageAccount
from tables.models import PythonCode, Secret
from realtime.models import (
    OpenAIRealtimeConfig,
    RealtimeAgentChat,
    RealtimeAgentDefinition,
)
from tables.models.graph_models import StorageFile
from tables.services.converter_service import ConverterService
from realtime.services.chat_converter import RealtimeChatConverter
from tools.models import PythonCodeTool

from .test_run_code_storage_credentials import GATEWAY_PATH, ORG_CREDENTIALS_PATH, FakeStorageGateway


@pytest.fixture
def gateway():
    fake = FakeStorageGateway()
    with (
        patch(GATEWAY_PATH, fake),
        patch(ORG_CREDENTIALS_PATH, return_value=SimpleNamespace(access_key="org-access", secret_key="org-secret")),
    ):
        yield fake


@pytest.fixture
def org(db):
    return Organization.objects.create(name="Org RealtimeStorage")


@pytest.fixture
def surface(org):
    return Surface.objects.create(org=org, name="voice-surface", instructions="")


@pytest.fixture
def chat(org, surface):
    agent_definition = AgentDefinition.objects.create(
        name="Voice Agent", org_id=org.id,
        instruction_list=[{"name": "Instruction_1.md", "content": "You are a helpful assistant"}],
    )
    AgentDefaultSurface.objects.create(agent_definition=agent_definition, surface=surface, place=SurfacePlace.REALTIME)
    openai_config = OpenAIRealtimeConfig.objects.create(
        custom_name="openai_test", model_name="gpt-4-realtime-preview",
        api_key_secret=Secret.objects.create(name="openai_api_key", value="encrypted_key", org=org), org=org,
    )
    return RealtimeAgentChat.objects.create(
        rt_agent_definition=RealtimeAgentDefinition.objects.create(agent_definition=agent_definition),
        openai_config=openai_config,
        connection_key="conn-key-123",
    )


def _allow_tools(surface, count: int) -> None:
    for index in range(count):
        tool = PythonCodeTool.objects.create(
            name=f"tool-{index}", description="", org=surface.org,
            python_code=PythonCode.objects.create(code="def main(**kw): return kw"),
        )
        SurfacePythonTool.objects.create(surface=surface, python_tool=tool, mode=ToolMode.ALLOW)


@pytest.mark.django_db
def test_a_tool_without_granted_files_starts_the_chat_without_an_account(gateway, surface, chat):
    _allow_tools(surface, 1)

    chat_data = RealtimeChatConverter(ConverterService()).convert(
        chat
    )

    assert chat_data.storage_credentials is None
    assert gateway.created == []
    assert not TemporaryStorageAccount.objects.filter(realtime_agent_chat=chat).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("tool_count", "minted"),
    [(0, False), (1, True), (2, True)],
    ids=["no-tool", "one-tool", "two-tools"],
)
def test_one_account_per_chat_only_when_a_tool_can_use_the_granted_files(
    gateway, org, surface, chat, tool_count, minted
):
    _allow_tools(surface, tool_count)
    grant = StorageFile.objects.create(org=org, name="report.txt", path="reports/report.txt")
    SurfaceStorageItem.objects.create(surface=surface, storage_file=grant, can_view="allow")

    chat_data = RealtimeChatConverter(ConverterService()).convert(
        chat
    )

    accounts = TemporaryStorageAccount.objects.filter(realtime_agent_chat=chat)
    if not minted:
        assert chat_data.storage_credentials is None
        assert gateway.created == [] and not accounts.exists()
        return
    assert (chat_data.storage_credentials.access_key, chat_data.storage_credentials.secret_key) == (
        "temp-access-1", "temp-secret-1",
    )
    assert list(accounts.values_list("access_key", flat=True)) == ["temp-access-1"]
    (account,) = gateway.created
    # Scoped to what the surface grants, under the org's own prefix.
    assert f"/org_{org.id}/reports/report.txt" in json.dumps(account["policy"])


@pytest.mark.django_db
def test_a_chat_whose_account_cannot_be_minted_starts_with_its_tools_without_storage(
    gateway, org, surface, chat, monkeypatch
):
    _allow_tools(surface, 1)
    grant = StorageFile.objects.create(org=org, name="report.txt", path="reports/report.txt")
    SurfaceStorageItem.objects.create(surface=surface, storage_file=grant, can_view="allow")

    async def refuse(**kwargs):
        raise ConnectionError("storage is down")

    monkeypatch.setattr(gateway, "create_service_account", refuse)

    chat_data = RealtimeChatConverter(ConverterService()).convert(chat)

    assert chat_data.storage_credentials is None
    (tool,) = chat_data.tools
    code = tool.data.python_code
    assert (code.use_storage, code.storage_allowed_paths, code.storage_org_prefix) == (
        False, None, None,
    )
    assert not TemporaryStorageAccount.objects.exists()
