"""Regression guard for secret resolution on the AgentDefinition realtime path.

The `agent_id` path resolves `rt_api_key_secret_id` -> a transport-sealed value
through `SecretResolver` before publishing to `realtime_agents:schema`. The
`agent_definition_id` path must behave identically: same carrier fields, same
org-scoped resolution. Merging `main` (which still read the removed plaintext
`RealtimeConfig.api_key` column) into the secrets branch broke exactly this
path, so both halves are pinned here — the key reaches the payload, and it can
only come from the agent's own realtime config.

`config` is a client-supplied `DictField`. Naming a Secret in it
(`rt_api_key_secret_id`) is ignored, whether the Secret belongs to another
organization or to the caller's own: the key a session uses is the one its
agent's realtime config names, which is what run admission checks.
"""

import json

import pytest
from rest_framework.test import APIClient

from agents.models import AgentDefinition
from rbac.models import Organization
from tables.models.realtime_models import OpenAIRealtimeConfig, RealtimeAgentDefinition
from tables.services.secrets import secret_service
from tests.fixtures import *  # noqa: F401,F403
from tests.sealed_values import open_sealed

NAMED_PLAINTEXT = "sk-named-in-config-must-never-be-sent-9c02"
REALTIME_PLAINTEXT = "sk-rt-definition-realtime-key"
TRANSCRIPTION_PLAINTEXT = "sk-rt-definition-transcription-key"


@pytest.fixture
def default_org_client(regular_user, default_org):
    # JWT auth is inert under tests/settings.py; force_authenticate is the only
    # pattern that produces a real user here.
    client = APIClient()
    client.force_authenticate(user=regular_user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(default_org.id))
    return client


@pytest.fixture
def openai_config(default_org):
    # Distinct plaintexts, so the payload proves each key came from its own secret.
    return OpenAIRealtimeConfig.objects.create(
        custom_name="rt-definition-openai-config",
        api_key_secret=secret_service.create(
            text=REALTIME_PLAINTEXT, org=default_org, name="rt-definition-key"
        ),
        transcription_api_key_secret=secret_service.create(
            text=TRANSCRIPTION_PLAINTEXT,
            org=default_org,
            name="rt-definition-transcription-key",
        ),
        org=default_org,
    )


@pytest.fixture
def rt_agent_definition(default_org, llm_config, openai_config):
    agent_definition = AgentDefinition.objects.create(
        org=default_org,
        name="voice-agent",
        description="Helps with voice tasks",
        instruction_list=[{"name": "Instruction_1.md", "content": "Be concise and helpful"}],
        llm_config=llm_config,
    )
    return RealtimeAgentDefinition.objects.create(
        agent_definition=agent_definition,
        openai_config=openai_config,
    )


def _published_payload(redis_client_mock) -> dict:
    channel, body = redis_client_mock.publish.call_args[0]
    assert channel == "realtime_agents:schema"
    return json.loads(body)


@pytest.mark.django_db
def test_agent_definition_realtime_keys_are_resolved_and_sealed(
    default_org_client, rt_agent_definition, redis_client_mock
):
    resp = default_org_client.post(
        "/api/init-realtime/",
        {"agent_definition_id": rt_agent_definition.pk},
        format="json",
    )

    assert resp.status_code == 201, resp.data

    payload = _published_payload(redis_client_mock)
    # Sealed values open to the `openai_config` fixture secrets.
    assert open_sealed(payload["rt_api_key"]) == REALTIME_PLAINTEXT
    assert open_sealed(payload["transcript_api_key"]) == TRANSCRIPTION_PLAINTEXT
    # Carriers are `exclude=True` — the id must never ride along to the consumer.
    assert "rt_api_key_secret_id" not in payload
    assert "transcript_api_key_secret_id" not in payload


@pytest.mark.django_db
@pytest.mark.parametrize("in_another_org", [True, False], ids=["other-org", "same-org"])
def test_config_cannot_swap_in_a_secret_other_than_the_agents_own(
    default_org_client, rt_agent_definition, default_org, redis_client_mock, in_another_org
):
    secret_org = (
        Organization.objects.create(name="Org Foreign RT Definition")
        if in_another_org
        else default_org
    )
    named_secret = secret_service.create(
        text=NAMED_PLAINTEXT, org=secret_org, name="named-in-config-key"
    )

    resp = default_org_client.post(
        "/api/init-realtime/",
        {
            "agent_definition_id": rt_agent_definition.pk,
            "config": {"rt_api_key_secret_id": named_secret.pk},
        },
        format="json",
    )

    assert resp.status_code == 201, resp.data
    payload = _published_payload(redis_client_mock)
    assert open_sealed(payload["rt_api_key"]) == REALTIME_PLAINTEXT
    published = "".join(str(call) for call in redis_client_mock.publish.call_args_list)
    assert NAMED_PLAINTEXT not in published
