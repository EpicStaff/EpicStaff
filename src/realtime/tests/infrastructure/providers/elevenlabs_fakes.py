"""Stand-ins for the ElevenLabs boundary: the convai REST API, Redis and the convai socket.

`FakeElevenLabs` is a stateful stand-in for the convai API (list / create / patch for
agents and tools); the `fake_api` and `provisioner` fixtures in `tests/infrastructure/conftest.py`
route the real provisioner to it.
"""

import asyncio
import json
import re

import httpx

# The tool name rule ElevenLabs is believed to enforce; a live POST /convai/tools with a
# 77-character name was rejected with 422.
_VALID_REMOTE_TOOL_NAME = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


class FakeElevenLabs:
    def __init__(self) -> None:
        self.agents: dict[str, dict] = {}
        self.tools: dict[str, dict] = {}
        self.page_size = 2
        self.fail_agent_patch = False
        # The listing (`agents` or `tools`) that keeps returning the same cursor.
        self.repeat_cursor_in: str | None = None
        # Every agent or tool create / update received, as (method, path).
        self.writes: list[tuple[str, str]] = []
        # Every request received, reads included.
        self.request_count = 0

    async def handle(self, request: httpx.Request) -> httpx.Response:
        # Yield to the loop so concurrent provisioning calls really interleave.
        await asyncio.sleep(0)
        self.request_count += 1
        path = request.url.path.removeprefix("/v1/convai")
        body = json.loads(request.content) if request.content else None
        resource = path.removeprefix("/")
        if request.method != "GET":
            self.writes.append((request.method, path))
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

    def tts_model_of(self, agent_id: str) -> str:
        return self.agents[agent_id]["conversation_config"]["tts"]["model_id"]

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


class FakeConvaiSocket:
    async def send(self, message: str) -> None:
        pass
