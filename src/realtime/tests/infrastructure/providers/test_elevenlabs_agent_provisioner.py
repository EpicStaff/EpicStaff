"""Two realtime configurations must never share one remote ElevenLabs agent.

`FakeElevenLabs` is a stateful stand-in for the ElevenLabs convai API (list / create /
patch for agents and tools), so each test provisions through the real provisioner and
then reads the remote agents back.
"""

import asyncio
import functools
import hashlib
import json
import re
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
import websockets

from domain.models.realtime_tool import RealtimeTool, ToolParameters
from infrastructure.providers.elevenlabs import elevenlabs_agent_provisioner as provisioner_module
from infrastructure.providers.elevenlabs import elevenlabs_realtime_agent_client as client_module
from infrastructure.providers.elevenlabs.elevenlabs_agent_provisioner import (
    ElevenLabsAgentProvisioner,
    remote_agent_name,
    remote_tool_prefix,
)
from infrastructure.providers.elevenlabs.elevenlabs_realtime_agent_client import (
    ElevenLabsRealtimeAgentClient,
)
from utils.singleton_meta import SingletonMeta

pytestmark = pytest.mark.asyncio

# The tool name rule ElevenLabs is believed to enforce; a live POST /convai/tools with a
# 77-character name was rejected with 422.
_VALID_REMOTE_TOOL_NAME = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
# The tool name of the live session that hit the 422: 54 characters.
_LONG_TOOL_NAME = "YesNoTool" * 6


class FakeElevenLabs:
    def __init__(self) -> None:
        self.agents: dict[str, dict] = {}
        self.tools: dict[str, dict] = {}
        self.page_size = 2
        self.fail_agent_patch = False
        # The listing (`agents` or `tools`) that keeps returning the same cursor.
        self.repeat_cursor_in: str | None = None
        self.request_count = 0

    async def handle(self, request: httpx.Request) -> httpx.Response:
        # Yield to the loop so concurrent provisioning calls really interleave.
        await asyncio.sleep(0)
        self.request_count += 1
        path = request.url.path.removeprefix("/v1/convai")
        body = json.loads(request.content) if request.content else None
        resource = path.removeprefix("/")
        if request.method == "GET" and resource == self.repeat_cursor_in:
            return httpx.Response(
                200, json={resource: [], "has_more": True, "next_cursor": "same"}
            )
        if path == "/agents" and request.method == "GET":
            # Paginated like the real API; `search` is deliberately ignored so the
            # provisioner has to follow the cursor to find an agent on a later page.
            listing = [{"agent_id": i, "name": a["name"]} for i, a in self.agents.items()]
            start = int(request.url.params.get("cursor", 0))
            page = listing[start : start + self.page_size]
            has_more = start + self.page_size < len(listing)
            return httpx.Response(
                200,
                json={
                    "agents": page,
                    "has_more": has_more,
                    "next_cursor": str(start + self.page_size) if has_more else None,
                },
            )
        if path == "/agents/create":
            agent_id = f"agent_{len(self.agents) + 1}"
            self._record_inline_tools(body)
            self.agents[agent_id] = body
            return httpx.Response(200, json={"agent_id": agent_id})
        if path.startswith("/agents/") and request.method == "PATCH":
            if self.fail_agent_patch:
                return httpx.Response(422, json={"detail": "invalid"})
            self._record_inline_tools(body)
            self.agents[path.removeprefix("/agents/")] = body
            return httpx.Response(200, json={})
        if path == "/tools" and request.method == "GET":
            # Paginated and `search`-blind for the same reason as the agents listing.
            listing = [{"id": i, **t} for i, t in self.tools.items()]
            start = int(request.url.params.get("cursor", 0))
            page = listing[start : start + self.page_size]
            has_more = start + self.page_size < len(listing)
            return httpx.Response(
                200,
                json={
                    "tools": page,
                    "has_more": has_more,
                    "next_cursor": str(start + self.page_size) if has_more else None,
                },
            )
        if path == "/tools" and request.method == "POST":
            if not _VALID_REMOTE_TOOL_NAME.match(body["tool_config"]["name"]):
                return httpx.Response(422, json={"detail": "invalid tool name"})
            tool_id = f"tool_{len(self.tools) + 1}"
            self.tools[tool_id] = body
            return httpx.Response(200, json={"id": tool_id})
        if path.startswith("/tools/") and request.method == "PATCH":
            if not _VALID_REMOTE_TOOL_NAME.match(body["tool_config"]["name"]):
                return httpx.Response(422, json={"detail": "invalid tool name"})
            self.tools[path.removeprefix("/tools/")] = body
            return httpx.Response(200, json={})
        return httpx.Response(404)

    def _record_inline_tools(self, agent_body: dict) -> None:
        # Mirrors what was observed live: an inline `prompt.tools` definition left an
        # extra workspace tool record named after the inline (plain) tool name.
        inline_tools = agent_body["conversation_config"]["agent"]["prompt"].get("tools", [])
        for inline_tool in inline_tools:
            tool_id = f"tool_{len(self.tools) + 1}"
            self.tools[tool_id] = {
                "tool_config": {
                    "type": inline_tool["type"],
                    "name": inline_tool["name"],
                    "description": inline_tool["description"],
                }
            }

    def prompt_section_of(self, agent_id: str) -> dict:
        return self.agents[agent_id]["conversation_config"]["agent"]["prompt"]

    def prompt_of(self, agent_id: str) -> str:
        return self.prompt_section_of(agent_id)["prompt"]

    def tool_records_of(self, agent_id: str) -> list[dict]:
        tool_ids = self.prompt_section_of(agent_id)["tool_ids"]
        return [self.tools[tool_id]["tool_config"] for tool_id in tool_ids]

    def voice_id_of(self, agent_id: str) -> str:
        return self.agents[agent_id]["conversation_config"]["tts"]["voice_id"]

    def tool_names_of(self, agent_id: str) -> list[str]:
        return [record["name"] for record in self.tool_records_of(agent_id)]

    def tool_record_names(self) -> list[str]:
        return [tool["tool_config"]["name"] for tool in self.tools.values()]


class FakeRedis:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    async def get(self, key):
        return self.values.get(key)

    async def set(self, key, value, ex=None):
        self.values[key] = value

    async def delete(self, key):
        self.values.pop(key, None)


@pytest.fixture
def fake_api(monkeypatch) -> FakeElevenLabs:
    api = FakeElevenLabs()
    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        provisioner_module.httpx,
        "AsyncClient",
        functools.partial(real_async_client, transport=httpx.MockTransport(api.handle)),
    )
    return api


@pytest.fixture
def provisioner() -> ElevenLabsAgentProvisioner:
    # The provisioner is a process-wide singleton; drop it so each test gets an empty cache.
    SingletonMeta._instances.pop(ElevenLabsAgentProvisioner, None)
    redis_service = SimpleNamespace(aioredis_client=FakeRedis())
    yield ElevenLabsAgentProvisioner(redis_service)
    SingletonMeta._instances.pop(ElevenLabsAgentProvisioner, None)


def _tool(name: str) -> RealtimeTool:
    return RealtimeTool(name=name, parameters=ToolParameters(properties={}))


def _described_tool(name: str, description: str, parameter: str) -> RealtimeTool:
    tool = RealtimeTool(
        name=name,
        parameters=ToolParameters(
            properties={parameter: {"type": "string"}}, required=[parameter]
        ),
    )
    tool.description = description
    return tool


async def _provision(
    provisioner,
    *,
    org_id,
    config_id,
    instructions,
    tools,
    temperature=None,
    voice="21m00Tcm4TlvDq8ikWAM",
) -> str:
    return await provisioner.get_or_create_agent(
        api_key="key",
        agent_name=remote_agent_name(org_id, config_id),
        tool_prefix=remote_tool_prefix(org_id, config_id),
        instructions=instructions,
        voice=voice,
        rt_tools=tools,
        llm_model="gemini-2.5-flash",
        temperature=temperature,
    )


async def test_two_configurations_get_separate_remote_agents_with_their_own_prompt_and_tools(
    provisioner, fake_api
):
    restricted = await _provision(
        provisioner, org_id=1, config_id=10, instructions="restricted", tools=[_tool("read_docs")]
    )
    permissive = await _provision(
        provisioner,
        org_id=1,
        config_id=11,
        instructions="permissive",
        tools=[_tool("read_docs"), _tool("delete_everything")],
    )

    assert restricted != permissive
    assert fake_api.prompt_of(restricted) == "restricted"
    assert fake_api.tool_names_of(restricted) == ["o1r10__read_docs"]
    assert fake_api.prompt_of(permissive) == "permissive"
    assert fake_api.tool_names_of(permissive) == [
        "o1r11__read_docs",
        "o1r11__delete_everything",
    ]


async def test_configurations_in_different_organizations_get_separate_agents(
    provisioner, fake_api
):
    first = await _provision(provisioner, org_id=1, config_id=5, instructions="org one", tools=[])
    second = await _provision(provisioner, org_id=2, config_id=5, instructions="org two", tools=[])

    assert first != second
    assert fake_api.prompt_of(first) == "org one"
    assert fake_api.prompt_of(second) == "org two"


async def test_cache_hit_returns_the_configurations_own_agent_even_for_identical_content(
    provisioner, fake_api
):
    first = await _provision(provisioner, org_id=1, config_id=10, instructions="same", tools=[])
    second = await _provision(provisioner, org_id=1, config_id=11, instructions="same", tools=[])
    first_again = await _provision(
        provisioner, org_id=1, config_id=10, instructions="same", tools=[]
    )

    assert first != second
    assert first_again == first
    assert len(fake_api.agents) == 2


async def test_reprovisioning_one_configuration_leaves_the_other_untouched(provisioner, fake_api):
    keep = await _provision(provisioner, org_id=1, config_id=10, instructions="keep", tools=[])
    changed = await _provision(provisioner, org_id=1, config_id=11, instructions="v1", tools=[])

    await _provision(provisioner, org_id=1, config_id=11, instructions="v2", tools=[])

    assert fake_api.prompt_of(keep) == "keep"
    assert fake_api.prompt_of(changed) == "v2"


async def test_reverting_a_configuration_reprovisions_instead_of_serving_the_edited_agent(
    provisioner, fake_api
):
    agent_id = await _provision(provisioner, org_id=1, config_id=10, instructions="v1", tools=[])
    await _provision(provisioner, org_id=1, config_id=10, instructions="v2", tools=[])

    reverted = await _provision(provisioner, org_id=1, config_id=10, instructions="v1", tools=[])

    assert reverted == agent_id
    assert fake_api.prompt_of(agent_id) == "v1"


async def test_existing_agent_beyond_the_first_page_is_updated_not_duplicated(
    provisioner, fake_api
):
    for config_id in range(1, 6):
        await _provision(
            provisioner, org_id=1, config_id=config_id, instructions=f"c{config_id}", tools=[]
        )
    agent_count = len(fake_api.agents)
    # A changed prompt forces a cache miss, so the provisioner must search again.
    await _provision(provisioner, org_id=1, config_id=5, instructions="c5 edited", tools=[])

    assert len(fake_api.agents) == agent_count
    assert any(
        agent["name"] == remote_agent_name(1, 5)
        and agent["conversation_config"]["agent"]["prompt"]["prompt"] == "c5 edited"
        for agent in fake_api.agents.values()
    )


async def test_failed_update_is_not_cached_as_if_the_agent_held_the_new_content(
    provisioner, fake_api
):
    agent_id = await _provision(provisioner, org_id=1, config_id=10, instructions="v1", tools=[])
    fake_api.fail_agent_patch = True

    served = await _provision(provisioner, org_id=1, config_id=10, instructions="v2", tools=[])
    fake_api.fail_agent_patch = False
    retried = await _provision(provisioner, org_id=1, config_id=10, instructions="v2", tools=[])

    assert served == agent_id
    assert retried == agent_id
    assert fake_api.prompt_of(agent_id) == "v2"


async def test_concurrent_first_sessions_of_one_configuration_create_one_agent(
    provisioner, fake_api
):
    agent_ids = await asyncio.gather(
        *(
            _provision(provisioner, org_id=1, config_id=10, instructions="same", tools=[])
            for _ in range(3)
        )
    )

    assert len(set(agent_ids)) == 1
    assert len(fake_api.agents) == 1


async def test_a_listing_whose_cursor_never_advances_raises_instead_of_looping(
    provisioner, fake_api
):
    fake_api.repeat_cursor_in = "agents"

    with pytest.raises(RuntimeError, match="pagination is not advancing"):
        await _provision(provisioner, org_id=1, config_id=10, instructions="x", tools=[])

    assert fake_api.agents == {}


async def test_a_tool_listing_whose_cursor_never_advances_raises_instead_of_creating_a_duplicate(
    provisioner, fake_api
):
    fake_api.repeat_cursor_in = "tools"

    with pytest.raises(RuntimeError, match="tools listing repeated cursor"):
        await _provision(
            provisioner, org_id=1, config_id=10, instructions="x", tools=[_tool("lookup")]
        )

    assert fake_api.tools == {}
    assert fake_api.agents == {}


async def test_an_agent_cached_before_tool_records_were_per_agent_is_reprovisioned(
    provisioner, fake_api
):
    name = remote_agent_name(1, 10)
    tool = _described_tool("lookup", "Looks up orders", "order_id")
    # The remote state before per-agent tool records: one account-wide record named
    # after the tool alone, which the agent points at.
    fake_api.tools["tool_shared"] = {
        "tool_config": {"type": "client", "name": "lookup", "description": "someone else's"}
    }
    fake_api.agents["agent_old"] = {
        "name": name,
        "conversation_config": {
            "agent": {
                "prompt": {
                    "prompt": "same",
                    "tools": [{"type": "client", "tool_id": "tool_shared", "name": "lookup"}],
                }
            }
        },
    }
    # The cache entry exactly as the provisioner wrote it before tool record names
    # were part of the content hash.
    old_hash_source = json.dumps(
        {
            "instructions": "same",
            "voice": "21m00Tcm4TlvDq8ikWAM",
            "tools": [
                f"{tool.name}:{tool.description}:{tool.parameters.model_dump_json()}"
            ],
            "llm": "gemini-2.5-flash",
            "tts_model": "eleven_turbo_v2",
            "language": None,
        },
        sort_keys=True,
    )
    redis = provisioner.redis_service.aioredis_client
    redis.values[provisioner._cache_key("key", name)] = json.dumps(
        {
            "agent_id": "agent_old",
            "content_hash": hashlib.md5(old_hash_source.encode()).hexdigest(),
        }
    )

    agent_id = await _provision(
        provisioner, org_id=1, config_id=10, instructions="same", tools=[tool]
    )

    assert agent_id == "agent_old"
    [record] = fake_api.tool_records_of(agent_id)
    assert record["name"] == "o1r10__lookup"
    assert record["description"] == "Looks up orders"
    assert fake_api.tools["tool_shared"]["tool_config"]["description"] == "someone else's"


async def test_an_agent_cached_while_pointing_at_agent_name_prefixed_tool_records_is_reprovisioned(
    provisioner, fake_api
):
    name = remote_agent_name(1, 10)
    tool = _described_tool("lookup", "Looks up orders", "order_id")
    long_prefixed_name = f"{name}__lookup"
    # The remote state while tool records were prefixed with the full agent name.
    fake_api.tools["tool_long"] = {
        "tool_config": {"type": "client", "name": long_prefixed_name, "description": "old"}
    }
    fake_api.agents["agent_old"] = {
        "name": name,
        "conversation_config": {
            "agent": {
                "prompt": {
                    "prompt": "same",
                    "tools": [{"type": "client", "tool_id": "tool_long", "name": "lookup"}],
                }
            }
        },
    }
    # The cache entry exactly as the provisioner wrote it with agent-name-prefixed records.
    old_hash_source = json.dumps(
        {
            "instructions": "same",
            "voice": "21m00Tcm4TlvDq8ikWAM",
            "tools": [
                f"{long_prefixed_name}:{tool.name}:{tool.description}:{tool.parameters.model_dump_json()}"
            ],
            "llm": "gemini-2.5-flash",
            "tts_model": "eleven_turbo_v2",
            "language": None,
        },
        sort_keys=True,
    )
    redis = provisioner.redis_service.aioredis_client
    redis.values[provisioner._cache_key("key", name)] = json.dumps(
        {
            "agent_id": "agent_old",
            "content_hash": hashlib.md5(old_hash_source.encode()).hexdigest(),
        }
    )

    agent_id = await _provision(
        provisioner, org_id=1, config_id=10, instructions="same", tools=[tool]
    )

    assert agent_id == "agent_old"
    [record] = fake_api.tool_records_of(agent_id)
    assert record["name"] == "o1r10__lookup"
    assert record["description"] == "Looks up orders"


async def test_a_54_character_tool_name_yields_a_remote_tool_record_name_elevenlabs_accepts(
    provisioner, fake_api
):
    assert len(_LONG_TOOL_NAME) == 54

    agent_id = await _provision(
        provisioner,
        org_id=2,
        config_id=2,
        instructions="x",
        tools=[_tool(_LONG_TOOL_NAME)],
    )

    [record] = fake_api.tool_records_of(agent_id)
    assert record["name"] == f"o2r2__{_LONG_TOOL_NAME}"
    assert len(record["name"]) <= 64


async def test_the_fake_api_rejects_the_agent_name_prefixed_tool_name_elevenlabs_rejected_live(
    provisioner, fake_api
):
    # Pins the fake to the live failure, so the test above would catch a regression.
    with pytest.raises(httpx.HTTPStatusError) as error:
        await provisioner.get_or_create_agent(
            api_key="key",
            agent_name=remote_agent_name(2, 2),
            tool_prefix=f"{remote_agent_name(2, 2)}__",
            instructions="x",
            voice="21m00Tcm4TlvDq8ikWAM",
            rt_tools=[_tool(_LONG_TOOL_NAME)],
            llm_model="gemini-2.5-flash",
        )

    assert error.value.response.status_code == 422
    assert fake_api.tools == {}
    assert fake_api.agents == {}


async def test_tool_prefixes_of_different_configurations_never_collide():
    prefixes = {
        remote_tool_prefix(org_id, config_id)
        for org_id, config_id in [(1, 23), (12, 3), (123, 1), (1, 231)]
    }

    assert len(prefixes) == 4
    assert remote_tool_prefix(2, 2) == "o2r2__"


async def test_editing_only_a_tool_description_reprovisions_the_agent(provisioner, fake_api):
    tool = _tool("read_docs")
    tool.description = "old description"
    agent_id = await _provision(
        provisioner, org_id=1, config_id=10, instructions="same", tools=[tool]
    )
    edited = _tool("read_docs")
    edited.description = "new description"

    await _provision(provisioner, org_id=1, config_id=10, instructions="same", tools=[edited])

    [record] = fake_api.tool_records_of(agent_id)
    assert record["description"] == "new description"


@pytest.mark.parametrize("temperature", [0.0, 0.7], ids=["zero", "set"])
async def test_the_agent_prompt_carries_the_configured_temperature(provisioner, fake_api, temperature):
    agent_id = await _provision(
        provisioner, org_id=1, config_id=10, instructions="x", tools=[], temperature=temperature
    )

    assert fake_api.prompt_section_of(agent_id)["temperature"] == temperature


async def test_an_unset_temperature_is_left_to_the_elevenlabs_default(provisioner, fake_api):
    agent_id = await _provision(provisioner, org_id=1, config_id=10, instructions="x", tools=[])

    # An explicit null would tell ElevenLabs to send no temperature to the LLM at all.
    assert "temperature" not in fake_api.prompt_section_of(agent_id)


async def test_changing_only_the_temperature_reprovisions_the_agent(provisioner, fake_api):
    agent_id = await _provision(
        provisioner, org_id=1, config_id=10, instructions="same", tools=[], temperature=0.2
    )

    await _provision(
        provisioner, org_id=1, config_id=10, instructions="same", tools=[], temperature=0.9
    )

    assert fake_api.prompt_section_of(agent_id)["temperature"] == 0.9


_ELEVENLABS_DEFAULT_VOICE_ID = "21m00Tcm4TlvDq8ikWAM"


@pytest.mark.parametrize(
    ("stored_voice", "expected_voice_id"),
    [
        ("Puck", _ELEVENLABS_DEFAULT_VOICE_ID),
        ("kore", _ELEVENLABS_DEFAULT_VOICE_ID),
        ("Alloy", _ELEVENLABS_DEFAULT_VOICE_ID),
        ("marin", _ELEVENLABS_DEFAULT_VOICE_ID),
        ("fable", _ELEVENLABS_DEFAULT_VOICE_ID),
        ("onyx", _ELEVENLABS_DEFAULT_VOICE_ID),
        ("nova", _ELEVENLABS_DEFAULT_VOICE_ID),
        ("", _ELEVENLABS_DEFAULT_VOICE_ID),
        (None, _ELEVENLABS_DEFAULT_VOICE_ID),
        ("pNInz6obpgDQGcFmaJgB", "pNInz6obpgDQGcFmaJgB"),
    ],
    ids=[
        "gemini-voice",
        "gemini-voice-lowercase",
        "openai-voice-capitalized",
        "openai-voice",
        "retired-openai-fable",
        "retired-openai-onyx",
        "retired-openai-nova",
        "empty",
        "none",
        "elevenlabs-voice-id-passes-through",
    ],
)
async def test_the_agent_gets_an_elevenlabs_voice_even_when_the_definition_holds_another_providers_voice(
    provisioner, fake_api, stored_voice, expected_voice_id
):
    """A definition switched to ElevenLabs keeps its old voice; ElevenLabs rejects that name."""
    agent_id = await _provision(
        provisioner, org_id=1, config_id=10, instructions="x", tools=[], voice=stored_voice
    )

    assert fake_api.voice_id_of(agent_id) == expected_voice_id


async def test_another_providers_voice_and_an_empty_voice_share_one_provisioned_agent(
    provisioner, fake_api
):
    """Both mean the default voice, so switching between them must not re-provision."""
    agent_id = await _provision(
        provisioner, org_id=1, config_id=10, instructions="same", tools=[], voice="Puck"
    )
    requests_after_first_provisioning = fake_api.request_count

    served = await _provision(
        provisioner, org_id=1, config_id=10, instructions="same", tools=[], voice=""
    )

    assert served == agent_id
    assert fake_api.request_count == requests_after_first_provisioning


class FakeConvaiSocket:
    async def send(self, message: str) -> None:
        pass


@pytest.mark.parametrize("stale_agent", [False, True], ids=["fresh", "stale-agent-reprovisioned"])
async def test_client_provisions_its_agent_with_its_temperature(
    provisioner, fake_api, monkeypatch, stale_agent
):
    handshakes: list[str] = []

    async def connect(url, extra_headers):
        handshakes.append(url)
        if stale_agent and len(handshakes) == 1:
            # The agent was deleted on ElevenLabs' side; the client re-provisions it.
            fake_api.agents.clear()
            raise websockets.exceptions.InvalidHandshake("HTTP 404")
        return FakeConvaiSocket()

    monkeypatch.setattr(client_module.websockets, "connect", connect)
    client = ElevenLabsRealtimeAgentClient(
        api_key="key",
        connection_key="conn",
        agent_provisioner=provisioner,
        org_id=1,
        rt_agent_definition_id=10,
        temperature=0.4,
    )

    await client.connect()

    assert len(handshakes) == (2 if stale_agent else 1)
    assert fake_api.prompt_section_of(client.agent_id)["temperature"] == 0.4


async def test_invalidate_cache_removes_the_entry_get_or_create_wrote(provisioner, fake_api):
    name = remote_agent_name(1, 10)
    await _provision(provisioner, org_id=1, config_id=10, instructions="v1", tools=[])
    redis = provisioner.redis_service.aioredis_client
    assert redis.values

    await provisioner.invalidate_cache(api_key="key", agent_name=name)

    assert redis.values == {}


async def test_the_remote_agent_is_named_after_organization_and_configuration(
    provisioner, fake_api
):
    agent_id = await _provision(provisioner, org_id=7, config_id=42, instructions="x", tools=[])

    assert fake_api.agents[agent_id]["name"] == "EpicStaff-org7-rtdef42"


async def test_same_named_tools_of_two_configurations_get_separate_remote_tool_records(
    provisioner, fake_api
):
    first = await _provision(
        provisioner,
        org_id=1,
        config_id=10,
        instructions="first",
        tools=[_described_tool("lookup", "Looks up orders", "order_id")],
    )
    second = await _provision(
        provisioner,
        org_id=1,
        config_id=11,
        instructions="second",
        tools=[_described_tool("lookup", "Looks up customers", "customer_email")],
    )

    assert len(fake_api.tools) == 2
    [first_record] = fake_api.tool_records_of(first)
    [second_record] = fake_api.tool_records_of(second)
    assert first_record["name"] == "o1r10__lookup"
    assert first_record["description"] == "Looks up orders"
    assert first_record["parameters"]["required"] == ["order_id"]
    assert second_record["name"] == "o1r11__lookup"
    assert second_record["description"] == "Looks up customers"
    assert second_record["parameters"]["required"] == ["customer_email"]


async def test_the_agent_references_its_own_tool_records_by_id_and_sends_no_inline_tools(
    provisioner, fake_api
):
    agent_id = await _provision(
        provisioner,
        org_id=1,
        config_id=10,
        instructions="x",
        tools=[_tool("read docs"), _described_tool("lookup", "Looks up orders", "order_id")],
    )

    prompt = fake_api.prompt_section_of(agent_id)
    assert "tools" not in prompt
    assert prompt["tool_ids"] == list(fake_api.tools)
    assert fake_api.tool_record_names() == ["o1r10__read_docs", "o1r10__lookup"]


async def test_an_agent_cached_with_inline_tools_is_reprovisioned_to_tool_ids(
    provisioner, fake_api
):
    name = remote_agent_name(1, 10)
    tool = _described_tool("lookup", "Looks up orders", "order_id")
    # The remote state while the payload carried inline tool definitions.
    fake_api.tools["tool_own"] = {
        "tool_config": {"type": "client", "name": "o1r10__lookup", "description": "Looks up orders"}
    }
    fake_api.agents["agent_old"] = {
        "name": name,
        "conversation_config": {
            "agent": {
                "prompt": {
                    "prompt": "same",
                    "tools": [{"type": "client", "tool_id": "tool_own", "name": "lookup"}],
                }
            }
        },
    }
    # The cache entry exactly as the provisioner wrote it for the inline-tools payload.
    old_hash_source = json.dumps(
        {
            "instructions": "same",
            "voice": "21m00Tcm4TlvDq8ikWAM",
            "tools": [
                f"o1r10__lookup:{tool.name}:{tool.description}:{tool.parameters.model_dump_json()}"
            ],
            "llm": "gemini-2.5-flash",
            "tts_model": "eleven_turbo_v2",
            "language": None,
        },
        sort_keys=True,
    )
    redis = provisioner.redis_service.aioredis_client
    redis.values[provisioner._cache_key("key", name)] = json.dumps(
        {
            "agent_id": "agent_old",
            "content_hash": hashlib.md5(old_hash_source.encode()).hexdigest(),
        }
    )

    agent_id = await _provision(
        provisioner, org_id=1, config_id=10, instructions="same", tools=[tool]
    )

    assert agent_id == "agent_old"
    prompt = fake_api.prompt_section_of(agent_id)
    assert "tools" not in prompt
    assert prompt["tool_ids"] == ["tool_own"]
    assert fake_api.tool_record_names() == ["o1r10__lookup"]


async def test_reprovisioning_one_configuration_leaves_the_others_tool_record_untouched(
    provisioner, fake_api
):
    keep = await _provision(
        provisioner,
        org_id=1,
        config_id=10,
        instructions="keep",
        tools=[_described_tool("lookup", "Looks up orders", "order_id")],
    )
    changed = await _provision(
        provisioner,
        org_id=1,
        config_id=11,
        instructions="v1",
        tools=[_described_tool("lookup", "Looks up customers", "customer_email")],
    )

    await _provision(
        provisioner,
        org_id=1,
        config_id=11,
        instructions="v2",
        tools=[_described_tool("lookup", "Looks up invoices", "invoice_id")],
    )

    [kept_record] = fake_api.tool_records_of(keep)
    [changed_record] = fake_api.tool_records_of(changed)
    assert kept_record["description"] == "Looks up orders"
    assert kept_record["parameters"]["required"] == ["order_id"]
    assert changed_record["description"] == "Looks up invoices"
    assert len(fake_api.tools) == 2


async def test_existing_tool_beyond_the_first_page_is_updated_not_duplicated(
    provisioner, fake_api
):
    tools = [_described_tool(f"tool_{index}", "v1", "query") for index in range(5)]
    agent_id = await _provision(
        provisioner, org_id=1, config_id=10, instructions="x", tools=tools
    )
    tool_count = len(fake_api.tools)
    edited = [_described_tool(f"tool_{index}", "v2", "query") for index in range(5)]

    await _provision(provisioner, org_id=1, config_id=10, instructions="x", tools=edited)

    assert tool_count == 5
    assert len(fake_api.tools) == tool_count
    assert [record["description"] for record in fake_api.tool_records_of(agent_id)] == ["v2"] * 5


async def test_client_without_a_configuration_id_refuses_to_provision():
    client = ElevenLabsRealtimeAgentClient(
        api_key="key",
        connection_key="conn",
        agent_provisioner=MagicMock(),
        org_id=1,
        rt_agent_definition_id=None,
    )

    with pytest.raises(ValueError, match="rt_agent_definition_id"):
        client.agent_name


async def test_client_name_comes_from_its_organization_and_configuration():
    client = ElevenLabsRealtimeAgentClient(
        api_key="key",
        connection_key="conn",
        agent_provisioner=MagicMock(),
        org_id=3,
        rt_agent_definition_id=9,
    )

    assert client.agent_name == remote_agent_name(3, 9)
    assert client.tool_prefix == remote_tool_prefix(3, 9)


async def test_client_without_a_configuration_id_has_no_tool_prefix():
    client = ElevenLabsRealtimeAgentClient(
        api_key="key",
        connection_key="conn",
        agent_provisioner=MagicMock(),
        org_id=1,
        rt_agent_definition_id=None,
    )

    with pytest.raises(ValueError, match="rt_agent_definition_id"):
        client.tool_prefix
