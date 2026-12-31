from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .storage_scope import StorageAction

__all__ = [
    "CodeResultRecipient",
    "ExecutionRequest",
    "ExecutionStorageCredentials",
    "sandbox_scope",
]


def sandbox_scope(org_id: int | None) -> str | None:
    """The opaque scope the sandbox keeps an organization's resources and runs under.

    The sandbox knows no organizations: it only compares this value. It finds a venv's
    custom libraries within one scope, and it caps how many executions one scope has in
    flight, so every producer derives the value here, from the same trusted org id.
    """
    return str(org_id) if org_id is not None else None


class CodeResultRecipient(StrEnum):
    """The service a sandbox execution's result is published to.

    Names the result channel through `code_result_channel` (src/shared/redis_keys):
    every service reads only its own.
    """

    CREW = "crew"
    AGENT = "agent"
    REALTIME = "realtime"
    DJANGO = "django"


class ExecutionStorageCredentials(BaseModel):
    """Object-store credentials the producer issues for one execution.

    Plaintext, so both keys are kept out of `repr()` and therefore out of log lines.
    """

    model_config = ConfigDict(frozen=True, from_attributes=True)

    access_key: str = Field(min_length=1, repr=False)
    secret_key: str = Field(min_length=1, repr=False)
    # The same scope fields as `StorageCredentials`: the sandbox hands them to the
    # in-sandbox storage library, which refuses disallowed operations up front.
    shared_actions: list[StorageAction] | None = None
    own_paths: list[str] = Field(default_factory=list)


class ExecutionRequest(BaseModel):
    """The body a producer posts to the sandbox's `POST /executions`.

    The sandbox's submit schema subclasses this one, so the field set and types are the
    wire contract on both sides. `secrets` carries transport-sealed values (the
    sandbox opens them), `storage_credentials` carries plaintext; both are
    excluded from `repr()`.
    """

    model_config = ConfigDict(frozen=True, from_attributes=True)

    execution_id: str
    # Optional: tool paths at session start can submit without a session.
    session_id: int | None = None
    code: str
    entrypoint: str
    global_kwargs: dict[str, Any] = {}
    func_kwargs: dict[str, Any] = {}
    secrets: dict[str, Any] = Field(default={}, repr=False)
    venv_id: int | None = None
    # The venv the sandbox builds for a built-in node (`file_extractor`,
    # `audio_transcription`); never together with `venv_id`.
    system_venv: str | None = None
    use_storage: bool = False
    storage_allowed_paths: list[str] = []
    storage_org_prefix: str | None = None
    storage_credentials: ExecutionStorageCredentials | None = Field(default=None, repr=False)
    timeout: float | None = None
    # The producer itself: the sandbox publishes the result to that service's own channel.
    reply_to: CodeResultRecipient
    # The organization the run belongs to, as `sandbox_scope(org_id)`. Set by the
    # producer from the org id it trusts, never from the code's own globals: the sandbox
    # caps how many executions each scope has accepted and serves the scopes' queued jobs
    # in turn. The manager alone reads it -- it is not handed to the worker or the code.
    scope: str | None = None
