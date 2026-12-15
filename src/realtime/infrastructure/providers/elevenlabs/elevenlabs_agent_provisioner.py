import asyncio
import hashlib
import json
from collections.abc import AsyncIterator

import httpx
from domain.models.realtime_tool import RealtimeTool
from loguru import logger
from src.shared.realtime_voices import voice_ids
from utils.singleton_meta import SingletonMeta

from infrastructure.messaging.redis_service import RedisService

_EL_API_BASE = "https://api.elevenlabs.io/v1"
_DEFAULT_LLM = "gemini-2.5-flash"
_HTTP_TIMEOUT = 30.0
_CACHE_TTL = 3600  # 1 hour
_LISTING_PAGE_SIZE = 100
_TOOL_NAME_SEPARATOR = "__"
# The TTS models used when the voice configuration names none.
_TTS_MODEL_EN = "eleven_turbo_v2"
_TTS_MODEL_MULTILINGUAL = "eleven_flash_v2_5"
# The agent payload carries no language: the language is sent per conversation, as an
# override when the conversation starts. The rule "a v2 model for English, a v2.5 model
# for any other language" is kept from the earlier fixed choice of `_TTS_MODEL_EN` and
# `_TTS_MODEL_MULTILINGUAL`; nothing in this repository documents where it comes from.
# So a configured Turbo or Flash model is swapped for its counterpart of the same family
# and the other version: the agent follows the version rule and keeps the user's Turbo
# or Flash choice. Every other model is sent as configured.
_ENGLISH_COUNTERPART = {
    "eleven_turbo_v2_5": "eleven_turbo_v2",
    "eleven_flash_v2_5": "eleven_flash_v2",
}
_MULTILINGUAL_COUNTERPART = {
    english_model: multilingual_model
    for multilingual_model, english_model in _ENGLISH_COUNTERPART.items()
}
# Part of the content hash. Change it whenever the agent payload changes shape without
# its inputs changing, so agents cached under the previous shape are re-provisioned.
_AGENT_PAYLOAD_SHAPE = "prompt.tool_ids"
_DEFAULT_VOICE_ID = "21m00Tcm4TlvDq8ikWAM"  # Rachel
# Voice names of the other providers, lowercased. A definition switched to ElevenLabs
# keeps the OpenAI or Gemini voice it held, and ElevenLabs rejects such a name as a
# tts.voice_id, so these get the default voice. `fable`, `onyx` and `nova` are older
# OpenAI voices, no longer in the catalog, that existing definitions may still hold.
_NON_ELEVENLABS_VOICE_NAMES = frozenset(
    voice.lower() for voice in voice_ids("openai") | voice_ids("gemini") | {"fable", "onyx", "nova"}
)


def _elevenlabs_voice_id(voice: str | None) -> str:
    """Return `voice`, or the default voice when it is empty or another provider's voice."""
    if not voice or voice.lower() in _NON_ELEVENLABS_VOICE_NAMES:
        return _DEFAULT_VOICE_ID
    return voice


def remote_agent_name(org_id: int, rt_agent_definition_id: int) -> str:
    """Return the name of the remote ElevenLabs agent owned by one realtime configuration.

    Provisioning PATCHes the agent it finds by name with the session's prompt and
    tools, so two configurations sharing a name would overwrite each other. The
    organization and the configuration are both part of the name to rule that out.
    """
    return f"EpicStaff-org{org_id}-rtdef{rt_agent_definition_id}"


def _is_english(language: str | None) -> bool:
    """Return whether `language` is English: empty, or `en` in any case with any region.

    `en`, `EN`, `en-US` and `en_GB` are all English.
    """
    language = (language or "").strip()
    if not language:
        return True
    primary_subtag = language.replace("_", "-").split("-", 1)[0]
    return primary_subtag.lower() == "en"


def _resolve_tts_model(configured_model: str | None, language: str | None) -> str:
    """Return the TTS model a remote agent speaking `language` is provisioned with.

    The configured model is used unchanged, except a Turbo or Flash model of the
    version that does not fit the language, which becomes its counterpart (see
    `_ENGLISH_COUNTERPART`). Any other model goes to ElevenLabs as configured, and
    ElevenLabs alone decides whether it accepts it.

    Args:
        configured_model: The voice configuration's model name. Empty picks the
            default model for the language.
        language: Language code of the conversation; see `_is_english`.
    """
    is_english = _is_english(language)
    if not configured_model:
        return _TTS_MODEL_EN if is_english else _TTS_MODEL_MULTILINGUAL
    counterparts = _ENGLISH_COUNTERPART if is_english else _MULTILINGUAL_COUNTERPART
    counterpart = counterparts.get(configured_model)
    if counterpart is None:
        return configured_model
    logger.info(
        "EL Provisioner: TTS model {!r} does not fit language {!r}, using its counterpart {!r}",
        configured_model,
        language,
        counterpart,
    )
    return counterpart


def _local_tool_name(rt_tool: RealtimeTool) -> str:
    return rt_tool.name.replace(" ", "_")


def remote_tool_prefix(org_id: int, rt_agent_definition_id: int) -> str:
    """Return the prefix of every remote ElevenLabs tool record owned by one realtime configuration.

    Tool records live account-wide and provisioning PATCHes the record it finds by
    name, so configurations sharing a tool name would overwrite each other's tool
    schema; the organization and the configuration are part of the prefix to rule
    that out. It is deliberately much shorter than `remote_agent_name`: ElevenLabs
    rejects (422) tool names longer than its limit, and the prefix eats into it.
    """
    return f"o{org_id}r{rt_agent_definition_id}{_TOOL_NAME_SEPARATOR}"


def remote_tool_name(tool_prefix: str, rt_tool: RealtimeTool) -> str:
    """Return the name of the remote ElevenLabs tool record for `rt_tool`.

    Args:
        tool_prefix: The owning configuration's `remote_tool_prefix`.
    """
    return f"{tool_prefix}{_local_tool_name(rt_tool)}"


def local_tool_name(tool_prefix: str, reported_tool_name: str) -> str:
    """Return the session-local tool name for a tool name reported by ElevenLabs.

    The agent references its tool records by id, so ElevenLabs reports the prefixed
    record name. An agent still holding the older inline tool definitions (its
    update failed, so it is served as-is) reports the local name instead, so the
    prefix is stripped only when present.

    Args:
        tool_prefix: The owning configuration's `remote_tool_prefix`.
    """
    return reported_tool_name.removeprefix(tool_prefix)


class ElevenLabsAgentProvisioner(metaclass=SingletonMeta):
    def __init__(self, redis_service: RedisService):
        self.redis_service = redis_service
        self._provision_locks: dict[str, asyncio.Lock] = {}

    async def _iterate_listing(
        self,
        client: httpx.AsyncClient,
        headers: dict[str, str],
        resource: str,
        search: str,
    ) -> AsyncIterator[dict]:
        """Yield every item of a paginated convai listing (`agents` or `tools`), page by page.

        `search` only narrows the listing server-side; callers still match names exactly.

        Raises:
            RuntimeError: The listing repeated a cursor. Treating that as "not found"
                would make the caller create a duplicate.
        """
        params: dict[str, str | int] = {"search": search, "page_size": _LISTING_PAGE_SIZE}
        seen_cursors: set[str] = set()
        while True:
            resp = await client.get(
                f"{_EL_API_BASE}/convai/{resource}", headers=headers, params=params
            )
            resp.raise_for_status()
            page = resp.json()
            for item in page.get(resource, []):
                yield item
            next_cursor = page.get("next_cursor")
            if not page.get("has_more") or not next_cursor:
                return
            if next_cursor in seen_cursors:
                raise RuntimeError(
                    f"ElevenLabs {resource} listing repeated cursor {next_cursor!r}; pagination is not advancing"
                )
            seen_cursors.add(next_cursor)
            params = {**params, "cursor": next_cursor}

    async def _find_tool_id(
        self, client: httpx.AsyncClient, headers: dict[str, str], tool_name: str
    ) -> str | None:
        """Return the id of the remote tool record with exactly this name, across all pages."""
        async for tool in self._iterate_listing(client, headers, "tools", tool_name):
            if tool.get("tool_config", {}).get("name") == tool_name:
                return tool["id"]
        return None

    async def _get_or_create_tool(
        self,
        client: httpx.AsyncClient,
        api_key: str,
        tool_prefix: str,
        rt_tool: RealtimeTool,
    ) -> str:
        headers = {"xi-api-key": api_key}
        search_name = remote_tool_name(tool_prefix, rt_tool)
        existing_tool_id = await self._find_tool_id(client, headers, search_name)

        payload = {
            "tool_config": {
                "type": "client",
                "name": search_name,
                "description": rt_tool.description or f"Executes {rt_tool.name}",
                "expects_response": True,
                "parameters": rt_tool.parameters.model_dump(exclude_none=True),
            }
        }

        if existing_tool_id:
            t_id = existing_tool_id
            logger.info(
                f"EL Provisioner: Found existing tool '{search_name}' with ID: {t_id}. Updating..."
            )
            update_resp = await client.patch(
                f"{_EL_API_BASE}/convai/tools/{t_id}", headers=headers, json=payload
            )
            update_resp.raise_for_status()
            return t_id
        else:
            logger.info(f"EL Provisioner: Tool '{search_name}' not found. Creating new...")
            create_resp = await client.post(
                f"{_EL_API_BASE}/convai/tools", headers=headers, json=payload
            )
            create_resp.raise_for_status()
            new_data = create_resp.json()
            return new_data["id"]

    def _cache_key(self, api_key: str, agent_name: str) -> str:
        """Return the cache key of one remote agent.

        The key identifies the remote agent, not its content: the agent is a single
        object that every provisioning overwrites, so a content-keyed entry could
        outlive the content the agent actually holds (edit, then revert within the TTL).
        """
        raw = json.dumps({"api_key": api_key, "agent_name": agent_name}, sort_keys=True)
        return f"el_agent:{hashlib.md5(raw.encode()).hexdigest()}"

    def _content_hash(
        self,
        tool_prefix: str,
        instructions: str,
        voice: str,
        rt_tools: list[RealtimeTool],
        llm_model: str,
        tts_model: str,
        language: str | None = None,
        temperature: float | None = None,
    ) -> str:
        # Everything provisioning sends must be in the hash: the agent payload and its tool
        # records, descriptions included. So must the names of the tool records the agent
        # points at (an agent cached while pointing at differently named records must not
        # be served) and the payload shape (the record ids themselves are only known after
        # provisioning).
        tools_repr = sorted(
            f"{remote_tool_name(tool_prefix, t)}:{t.name}:{t.description}:{t.parameters.model_dump_json()}"
            for t in rt_tools
        )
        raw = json.dumps(
            {
                "instructions": instructions,
                "voice": voice,
                "tools": tools_repr,
                "llm": llm_model,
                "tts_model": tts_model,
                "language": language,
                "temperature": temperature,
                "payload_shape": _AGENT_PAYLOAD_SHAPE,
            },
            sort_keys=True,
        )
        return hashlib.md5(raw.encode()).hexdigest()

    async def _find_agent_id(
        self, client: httpx.AsyncClient, headers: dict[str, str], agent_name: str
    ) -> str | None:
        """Return the id of the remote agent with exactly this name, across all pages."""
        async for agent in self._iterate_listing(client, headers, "agents", agent_name):
            if agent["name"] == agent_name:
                return agent["agent_id"]
        return None

    async def invalidate_cache(self, api_key: str, agent_name: str) -> None:
        cache_key = self._cache_key(api_key, agent_name)
        redis = self.redis_service.aioredis_client
        if redis:
            await redis.delete(cache_key)
            logger.info(f"EL Provisioner: cache invalidated for key={cache_key}")

    async def get_or_create_agent(
        self,
        api_key: str,
        agent_name: str,
        tool_prefix: str,
        instructions: str,
        voice: str,
        rt_tools: list[RealtimeTool],
        llm_model: str,
        tts_model: str | None = None,
        language: str | None = None,
        temperature: float | None = None,
    ) -> str:
        """Return the id of the remote agent `agent_name`, provisioned with this content.

        Args:
            agent_name: The configuration's `remote_agent_name`.
            tool_prefix: The same configuration's `remote_tool_prefix`; names its tool records.
            tts_model: The voice configuration's TTS model; empty picks the language's
                default. Fitted to `language` by `_resolve_tts_model`, and the fitted model
                is part of the cached content, so changing it re-provisions the agent.
            temperature: The agent LLM's temperature. None is left out of the payload, so a
                new agent gets the ElevenLabs default and an existing one keeps its value.
        """
        voice = _elevenlabs_voice_id(voice)
        tts_model = _resolve_tts_model(tts_model, language)
        logger.info(
            "EL Provisioner: get_or_create_agent | agent_name={!r} | voice_id={!r} | llm={!r}"
            " | tts_model={!r} | language={!r} | temperature={!r}",
            agent_name,
            voice,
            llm_model,
            tts_model,
            language,
            temperature,
        )
        cache_key = self._cache_key(api_key, agent_name)
        content_hash = self._content_hash(
            tool_prefix, instructions, voice, rt_tools, llm_model, tts_model, language, temperature
        )

        cached_agent_id = await self._cached_agent_id(cache_key, content_hash)
        if cached_agent_id:
            return cached_agent_id

        # One provisioning per remote agent at a time (within this process): concurrent
        # misses would otherwise create duplicate agents, or leave the cache describing
        # older content than the agent actually holds.
        async with self._provision_locks.setdefault(cache_key, asyncio.Lock()):
            cached_agent_id = await self._cached_agent_id(cache_key, content_hash)
            if cached_agent_id:
                return cached_agent_id

            agent_id, in_sync = await self._provision_agent(
                api_key,
                agent_name,
                tool_prefix,
                instructions,
                voice,
                rt_tools,
                llm_model,
                tts_model,
                temperature,
            )
            redis = self.redis_service.aioredis_client
            # Only an agent that holds this content may be cached under its hash.
            if redis and in_sync:
                entry = json.dumps({"agent_id": agent_id, "content_hash": content_hash})
                await redis.set(cache_key, entry, ex=_CACHE_TTL)
            return agent_id

    async def _cached_agent_id(self, cache_key: str, content_hash: str) -> str | None:
        redis = self.redis_service.aioredis_client
        if not redis:
            return None
        cached = await redis.get(cache_key)
        if not cached:
            return None
        entry = json.loads(cached)
        # A hash mismatch means the remote agent was last provisioned with other
        # content, so it must be re-provisioned rather than served.
        if entry["content_hash"] != content_hash:
            return None
        logger.info(f"EL Provisioner: cache hit → agent_id={entry['agent_id']}")
        return entry["agent_id"]

    async def _provision_agent(
        self,
        api_key: str,
        agent_name: str,
        tool_prefix: str,
        instructions: str,
        voice: str,
        rt_tools: list[RealtimeTool],
        llm_model: str,
        tts_model: str,
        temperature: float | None,
    ) -> tuple[str, bool]:
        """Create or update the remote agent.

        Returns:
            The agent id, and whether the remote agent now holds this content. It is
            False when updating an existing agent failed and it is served as-is.
        """
        in_sync = True
        headers = {"xi-api-key": api_key}

        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
            tool_ids = []
            for rt_tool in rt_tools:
                tid = await self._get_or_create_tool(client, api_key, tool_prefix, rt_tool)
                tool_ids.append(tid)

            existing_agent_id = await self._find_agent_id(client, headers, agent_name)
            agent_payload = self._build_agent_payload(
                agent_name, instructions, voice, tool_ids, llm_model, tts_model, temperature
            )

            if existing_agent_id:
                agent_id = existing_agent_id
                logger.info(f"EL Provisioner: Found existing agent '{agent_name}'. Updating...")
                res = await client.patch(
                    f"{_EL_API_BASE}/convai/agents/{agent_id}",
                    headers=headers,
                    json=agent_payload,
                )
                if not res.is_success:
                    in_sync = False
                    logger.warning(
                        f"EL Provisioner: PATCH agent failed ({res.status_code}): {res.text} — using existing agent as-is"
                    )
            else:
                logger.info(f"EL Provisioner: Agent '{agent_name}' not found. Creating...")
                res = await client.post(
                    f"{_EL_API_BASE}/convai/agents/create",
                    headers=headers,
                    json=agent_payload,
                )
                if not res.is_success:
                    logger.error(
                        f"EL Provisioner: POST agent create failed ({res.status_code}): {res.text}"
                    )
                res.raise_for_status()
                agent_id = res.json()["agent_id"]

        return agent_id, in_sync

    def _build_agent_payload(
        self,
        name: str,
        instructions: str,
        voice: str,
        tool_ids: list[str],
        llm_model: str,
        tts_model: str,
        temperature: float | None = None,
    ) -> dict:
        """Build the agent payload for the ElevenLabs API.

        Tools are referenced by the ids of the agent's own tool records, never sent
        inline: ElevenLabs deprecates inline `prompt.tools` in favour of
        `prompt.tool_ids`, and an inline definition left a second, plain-named
        record in the workspace next to the agent's own.

        An unset temperature is left out rather than sent as null: ElevenLabs reads
        `prompt.temperature: null` as "send no temperature to the LLM at all".
        """
        voice_id = _elevenlabs_voice_id(voice)

        prompt = {
            "prompt": instructions,
            "llm": llm_model,
            "first_message": "Hello! I am your AI assistant. How can I help you today?",
            "tool_ids": tool_ids,
        }
        if temperature is not None:
            prompt["temperature"] = temperature

        return {
            "name": name,
            "conversation_config": {
                "agent": {"prompt": prompt},
                "tts": {"voice_id": voice_id, "model_id": tts_model},
            },
        }
