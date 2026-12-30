"""
AgentContext: mutable conversation state for one loop run.

``AgentContext`` is created by ``AgentResolver`` before calling
``AgentLoop.run`` and is mutated in-place by the loop as assistant messages
and tool results are appended.  It is not shared across tasks, but one task may
run the loop more than once on it: ``StructuredOutputEnforcer`` does, once per
attempt.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from shared.models.agent_service import AgentSpec, ContextAttachment
from shared.models.ai_providers import LLMData

CancellationCheck = Callable[[], Awaitable[bool]]


class AgentContext:
    """Dumb conversation container: holds agent config and the growing messages list.

    ``messages`` starts empty; the prompt is built externally by the runner
    via ``PromptBuilder`` and injected via ``append_message`` before the loop
    starts.  ``correlation_id`` is carried through for logging and emitter
    correlation.  ``is_cancelled`` reports whether crew withdrew the run; the
    loop checks it before every LLM and tool call.  ``active_llm`` is the LLM
    the loop calls: ``agent.llm`` until ``switch_to_fallback``, then
    ``agent.fallback_llm`` for the rest of this context.
    ``reported_message_count`` is how many of ``messages`` the loop already handed
    to ``Emitter.on_llm_request`` (or skipped as replies and tool results), so each
    prompt message reaches the audit once.  ``llm_call_count`` numbers the LLM
    calls made in this context (1 for the first); ``Emitter.on_llm_request`` and
    ``Emitter.on_llm_reply`` carry it to pair a request with its reply.  It lives
    here, not in the loop's per-run state, because ``StructuredOutputEnforcer``
    runs the loop again on the same context for each attempt.
    """

    def __init__(
        self,
        agent: AgentSpec,
        attachments: list[ContextAttachment],
        correlation_id: str,
        messages: list[dict] | None = None,
        tool_choice: dict | None = None,
        *,
        is_cancelled: CancellationCheck,
        org_id: int | None = None,
        session_id: int | None = None,
        token_budget: int | None = None,
    ) -> None:
        self.agent = agent
        self.attachments = attachments
        self.correlation_id = correlation_id
        self.messages: list[dict] = messages if messages is not None else []
        self.tool_choice = tool_choice
        self.is_cancelled = is_cancelled
        self.org_id = org_id
        self.session_id = session_id
        self.token_budget = token_budget
        self.active_llm: LLMData = agent.llm
        self.on_fallback = False
        self.reported_message_count = 0
        self.llm_call_count = 0

    def append_message(self, message: dict) -> None:
        """Append a single message dict (OpenAI chat format) to the conversation history."""
        self.messages.append(message)

    def switch_to_fallback(self) -> None:
        """Make ``agent.fallback_llm`` the active LLM; the caller checks one is set."""
        self.active_llm = self.agent.fallback_llm
        self.on_fallback = True
