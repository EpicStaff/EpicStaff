"""
Emitter ABC: transport-agnostic output sink (Bridge pattern).

The Emitter is the Bridge between the agent execution layers (Runner,
AgentLoop) and the output transport (Redis Streams, WebSocket, etc.).
Concrete implementations differ in *when* they publish and *what* they
include.  ``RunnerFactory`` selects the implementation; neither Runner nor
AgentLoop knows which one is active.

Hooks mirror the lifecycle of a single ``AgentLoop`` execution:
``on_start`` → (``on_llm_request`` / ``on_chunk`` / ``on_llm_reply`` /
``on_tool_call`` / ``on_tool_result`` / ``on_warning`` / ``on_llm_fallback``) * N
→ ``on_final`` | ``on_error``.
``on_warning`` may fire at any point between ``on_start`` and
``on_final`` / ``on_error``; it is advisory and must never raise.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

from app.llm.client import LLMChunk
from shared.models.agent_service import AgentRequest, ToolResult
from shared.models.ai_providers import LLMData

if TYPE_CHECKING:
    # Annotation only: app.loop imports the emitters, so a runtime import would be circular.
    from app.loop.result import LoopResult


class Emitter(ABC):
    """Abstract output transport for agent execution events.

    Subclasses must implement all six lifecycle hooks.  Implementations may
    publish only the final result (``RedisStreamBatchEmitter``), also
    publish select events live (``RedisStreamToolEventEmitter``), or
    publish each event immediately (future ``RedisStreamDeltaEmitter``).

    ``RequestHandler`` holds a reference to the emitter and also constructs
    a fallback ``RedisStreamBatchEmitter`` directly when the factory itself
    fails, so ``on_error`` must be safe to call before ``on_start``.
    """

    @abstractmethod
    async def on_start(self, request: AgentRequest) -> None:
        """Called once before the runner begins execution."""
        ...

    @abstractmethod
    async def on_chunk(self, chunk: LLMChunk) -> None:
        """Called for each ``LLMChunk`` produced by ``LLMClient.chat``."""
        ...

    @abstractmethod
    async def on_tool_call(self, call: object) -> None:
        """Called when the loop dispatches a tool call to ``ToolRegistry``."""
        ...

    @abstractmethod
    async def on_tool_result(self, result: ToolResult) -> None:
        """Called after ``ToolRegistry.execute`` returns a ``ToolResult``."""
        ...

    @abstractmethod
    async def on_final(self, result: LoopResult) -> None:
        """Called once when the loop finishes successfully."""
        ...

    @abstractmethod
    async def on_warning(self, message: str) -> None:
        """Record an advisory, non-fatal warning to include in the response.

        Safe to call any time between on_start and on_final/on_error; must not raise.
        """
        ...

    @abstractmethod
    async def on_error(self, error: Exception) -> None:
        """Called when an unrecoverable error occurs at any pipeline stage.

        Must publish an ``agent.error`` envelope so downstream consumers
        are not left waiting.  Must not raise.
        """
        ...

    async def on_task_start(self, task_name: str, task_order: int) -> None:
        """Optional hook for multi-task runs (e.g. ``ListOfTasksRunner``).

        Called before each task in a sequence begins.  Default is a no-op;
        implementations that want to label live events with the current
        task (e.g. ``RedisStreamToolEventEmitter``) may override it.
        """
        return

    async def on_task_finish(self, task_name: str, task_order: int, result: LoopResult) -> None:
        """Optional hook for multi-task runs; called after each task completes
        successfully. Default is a no-op.
        """
        return

    async def on_llm_fallback(
        self, primary: LLMData, fallback: LLMData, error: BaseException
    ) -> None:
        """Optional hook: the loop switched from ``primary`` to ``fallback``
        after ``error`` escaped the primary's retries.

        Default is a no-op; ``RedisStreamToolEventEmitter`` publishes a live
        ``agent.llm_fallback`` envelope.  Must not raise.
        """
        return

    async def on_llm_request(
        self, messages: list[dict], llm_call: int, llm: LLMData, settings: dict
    ) -> None:
        """Optional hook: the loop is about to send LLM call ``llm_call`` to ``llm``.

        ``llm_call`` is ``AgentContext.llm_call_count``: it numbers the LLM calls of
        one context from 1, across every ``AgentLoop.run`` on it (the structured
        output enforcer runs the loop again per attempt), so it is unique within a
        task, unlike the loop's iteration count. ``on_llm_reply`` gets the same
        number for the reply to this call.

        Called before each LLM call. ``messages`` holds only the prompt messages added
        since the previous call (the system prompt, attachments and task prompt on the
        first; corrective and finalize prompts later), never the assistant or tool
        messages ``on_llm_reply`` and ``on_tool_result`` already report, so it is empty
        after a tool result. A fallback retry of the same call is reported too: with the
        same number, the fallback as ``llm`` and no messages.

        ``settings`` are the parameters this call is sent with, without the connection,
        extra headers and token prices. They are not masked yet.

        Default is a no-op; ``RedisStreamToolEventEmitter`` publishes a masked
        ``agent.llm_request`` envelope for the session audit. Must not raise; must not
        change ``messages`` or ``settings``, which the LLM still gets.
        """
        return

    async def on_llm_reply(self, message: dict, llm_call: int) -> None:
        """Optional hook: the LLM replied with ``message`` (an OpenAI-format assistant
        message: ``content`` and/or ``tool_calls``) to LLM call ``llm_call``, the
        number ``on_llm_request`` got for that call.

        Default is a no-op; ``RedisStreamToolEventEmitter`` publishes a masked
        ``agent.llm_reply`` envelope for the session audit. Must not raise; must not
        change ``message``, which stays in the conversation.
        """
        return

    def register_secret(self, value: str) -> None:
        """Optional hook: record a plaintext secret this run opened.

        Called by the code that opens it: ``AgentLoop`` for the LLM credentials,
        ``AgentResolver`` for the MCP tools' credentials. Default is a no-op;
        ``RedisStreamBatchEmitter`` masks the value out of ``agent.error`` and
        ``RedisStreamToolEventEmitter`` also out of every later live event, never
        out of ``agent.result`` (flow data for the next nodes). Implementations
        must never log or publish the value.
        """
        return

    def register_knowledge_tool(self, name: str) -> None:
        """Optional hook: record that ``name`` is a knowledge-search tool.

        Called by ``ToolRegistryBuilder`` while assembling the tool registry.
        Default is a no-op; implementations that suppress live tool events
        for knowledge tools (e.g. ``RedisStreamToolEventEmitter``) override it.
        """
        return

    async def on_knowledge_search(
        self,
        target: object,
        query: str,
        result: object,
        error: str | None = None,
        usage: object | None = None,
        duration_ms: int | None = None,
    ) -> None:
        """Optional hook: called after a knowledge-search executor finishes,
        carrying the search target, query, and result (or ``error`` when the
        search failed), plus the embedding ``usage`` the search consumed and
        the milliseconds the knowledge service call took (``duration_ms``).

        Default is a no-op; implementations that publish a dedicated
        ``agent.knowledge_search`` envelope override it.
        """
        return
