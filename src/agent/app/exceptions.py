"""
Domain exception hierarchy for the agent service.

All exceptions raised by service-layer code descend from
``AgentServiceError`` so callers can catch the entire domain at once or
target specific failure modes.  ``RequestHandler`` maps these onto
``emitter.on_error`` and always acks the stream message to avoid poison-pill
re-delivery.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.loop.result import LoopFailure


class AgentServiceError(Exception):
    """Base domain error for the agent service.

    The message is only logged, never sent to crew, except for
    ``InvalidOutputSchemaError``. Crew gets the fact ``app.emitters.failure_details``
    words: why the loop failed for a ``LoopFailedError``, the message of an
    ``InvalidOutputSchemaError``, "The agent failed." for any other error.
    """


class LoopFailedError(AgentServiceError):
    """A loop run a runner depended on ended in failure (LLM error or timeout).

    Carries the loop's ``failure``, so the emitter can tell crew why.
    """

    def __init__(self, message: str, failure: LoopFailure) -> None:
        super().__init__(message)
        self.failure = failure


class UnknownRunTypeError(AgentServiceError):
    """Raised when RunnerFactory receives a run_type with no registered runner."""


class UnknownToolRefError(AgentServiceError):
    """Raised when AgentResolver finds a tool_ref not present in request.tools pool."""


class UnknownCollectionRefError(AgentServiceError):
    """Raised when AgentResolver finds a collection_ref not present in request.collections pool."""


class UnknownS3RefError(AgentServiceError):
    """Raised when AgentResolver finds an s3_ref id not present in request.s3_files pool."""


class DataLoadError(AgentServiceError):
    """Raised when DataLoader cannot fetch or parse the AgentRequest from Redis K/V."""


class DuplicateToolNameError(AgentServiceError):
    """Raised when ToolRegistryBuilder detects a tool name collision (after sanitisation)."""


class SchemaValidationError(AgentServiceError):
    """Raised when output fails output_schema after all enforcement retries."""


class InvalidOutputSchemaError(AgentServiceError):
    """Raised when a task's output_schema cannot be used to check the output.

    Covers non-dict values, dicts missing a top-level "type" key (e.g. a bare
    field map saved instead of a full schema), schemas that fail jsonschema
    meta-validation, a ``$ref`` that is not local, a schema or output nested too
    deeply to check (a looping ``$ref`` hits the same limit), and a validation
    that overran its time limit.
    Not retried: the schema is broken, or (nesting too deep) the schema allows
    output too deep to check, so another LLM attempt is not expected to fix it.

    The message is shown to the user as it is, so the user can fix the schema:
    word it only from the task's own output_schema, never from the model's
    output, a provider's message or anything internal.
    """


class FallbackLLMFailedError(AgentServiceError):
    """Raised when the fallback LLM also fails after the primary LLM failed.

    The message names both configs and error classes only, never the provider's
    error text; the fallback's error is chained as ``__cause__``.
    """


class SecretDecryptionError(AgentServiceError):
    """Raised when a transport-sealed secret of an LLM config cannot be decrypted.

    Carries the config's name and the field (``api_key``, ``extra_headers``,
    ``connection``), never the value or its ciphertext.
    """

    def __init__(self, config_name: str, field_name: str) -> None:
        super().__init__(f'LLM config "{config_name}": {field_name} could not be decrypted.')
        self.config_name = config_name
        self.field_name = field_name


class RunCancelled(BaseException):
    """Raised when crew withdrew the run (the user stopped the session).

    A ``BaseException``, like ``asyncio.CancelledError``, so the ``except Exception``
    blocks in the loop and runners cannot turn it into a published result or error.
    """


class McpToolError(AgentServiceError):
    """Raised when an MCP tool call or discovery fails."""
