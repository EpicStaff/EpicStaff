"""Shared fixtures for the storage credential revoke tests: an org and a realtime chat owned by it."""

import pytest

from agents.models import AgentDefinition
from rbac.models import Organization
from realtime.models import OpenAIRealtimeConfig, RealtimeAgentChat, RealtimeAgentDefinition
from tables.models import Secret


@pytest.fixture
def org(db):
    return Organization.objects.create(name="Org Revoke")


@pytest.fixture
def realtime_chat(org, db):
    agent_definition = AgentDefinition.objects.create(
        name="Revoke Agent",
        org_id=org.id,
        description="agent",
        instruction_list=[{"name": "Instruction_1.md", "content": "be helpful"}],
    )
    rt_agent_definition = RealtimeAgentDefinition.objects.create(
        agent_definition=agent_definition
    )
    secret = Secret.objects.create(name="openai_api_key", value="encrypted", org=org)
    openai_config = OpenAIRealtimeConfig.objects.create(
        custom_name="openai_revoke",
        model_name="gpt-4-realtime-preview",
        api_key_secret=secret,
        org=org,
    )
    return RealtimeAgentChat.objects.create(
        rt_agent_definition=rt_agent_definition,
        openai_config=openai_config,
        connection_key="conn-key-revoke",
    )
