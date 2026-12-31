"""Wire contracts exchanged between the manager and the worker.

These are the serialized shapes that cross the manager/worker boundary (today an
in-process queue, later a network transport). They are presentation-layer only:
the manager builds an ``ExecutionJobMessage`` when it dispatches and the worker
emits an ``ExecutionResultMessage`` when it is done. Neither type may appear in
any domain or application module -- those layers work with their own models.
"""

from typing import Any

from foundation.schemas import Schema
from pydantic import Field

from common.result_recipients import ResultRecipient

__all__ = [
    "ExecutionJobMessage",
    "ExecutionResultMessage",
    "StorageCredentialsMessage",
    "StorageMutationsMessage",
    "WorkerHeartbeatMessage",
]


class WorkerHeartbeatMessage(Schema):
    """The worker's periodic sign of life: the execution ids it holds and its guaranteed slots.

    The manager reconciles its assignments against `execution_ids`: an assignment the
    worker does not report lost its pull response on the way and must be failed, since
    the still-beating run will never go silent.

    `guaranteed_slots` is the total number of executions the worker always runs at once,
    whatever its load -- not the number free right now. The manager subtracts its own
    count of executions in flight, which it keeps current, so a burst is admitted at
    once up to this total without waiting for the next beat.

    The `container_*` numbers are what the worker's container uses, for monitoring: the
    worker opens no port, so the manager reports them. One is absent when the worker
    could not read it, and the limit also when the container has none. `started_at` is
    when this worker run started, as a Unix time, for the same reason: a new one is a
    restart.
    """

    execution_ids: list[str] = Field(default_factory=list)
    guaranteed_slots: int = Field(ge=0)
    container_cpu_seconds: float | None = Field(default=None, ge=0)
    container_memory_bytes: int | None = Field(default=None, ge=0)
    container_memory_limit_bytes: int | None = Field(default=None, ge=0)
    started_at: float | None = Field(default=None, ge=0)


class StorageCredentialsMessage(Schema):
    """Object-store credentials issued upstream for one execution."""

    access_key: str
    secret_key: str
    shared_actions: list[str] | None = None
    own_paths: list[str] = Field(default_factory=list)


class ExecutionJobMessage(Schema):
    """One code-execution request handed from the manager to the worker."""

    execution_id: str
    venv_hash: str
    code: str
    entrypoint: str
    func_kwargs: dict[str, Any] = Field(default_factory=dict)
    global_kwargs: dict[str, Any] = Field(default_factory=dict)
    # Resolved plaintext. Transient: this message lives only in RAM and is never
    # persisted, so secrets reach the worker without ever touching disk.
    secrets: dict[str, str] = Field(default_factory=dict)
    use_storage: bool = False
    storage_allowed_paths: list[str] = Field(default_factory=list)
    storage_org_prefix: str | None = None
    # Issued by django_app, not by this service. Transient like `secrets`: RAM-only,
    # never persisted, so they reach the worker without ever touching disk.
    storage_credentials: StorageCredentialsMessage | None = None
    session_id: int | None = None
    # Per-job override; the worker falls back to its configured default when None.
    timeout: float | None = None
    # Routing hint only, echoed back on the result so the manager can publish it to the
    # producer's own channel. The worker never acts on it.
    reply_to: ResultRecipient
    # Wall-clock (`time.time()`) seconds when the job entered the run queue. The worker
    # fails the job instead of running it once it has waited longer than its queue
    # timeout. Wall clock, not monotonic, so it keeps its meaning across processes.
    queued_at: float | None = None


class StorageMutationsMessage(Schema):
    """Storage changes an execution reported, carried back for the manager to publish."""

    org_prefix: str
    session_id: int | None = None
    mutations: list[dict] = Field(default_factory=list)


class ExecutionResultMessage(Schema):
    """The outcome of one execution, handed from the worker back to the manager."""

    execution_id: str
    result: str | None = None
    stdout: str = ""
    stderr: str = ""
    returncode: int = 0
    # Why the sandbox failed the job itself (None when the code failed): a
    # `SandboxFailureCode` value. Only the code crosses this seam; the manager's result
    # publisher turns it into the published `error`. Typed as a plain string so a
    # manager older than its worker still accepts a code it does not know yet.
    failure_code: str | None = None
    mutations: StorageMutationsMessage | None = None
    # Echoed from the job so the publisher knows which result channel this one belongs on.
    reply_to: ResultRecipient
    # True only when the worker really executed the job. A job failed without running
    # (venv failed, dispatch failed, expired in the queue) keeps False, so it does not
    # count towards the drain rate admission control predicts queue waits from.
    ran: bool = False
    # Only names the session in the publisher's BENCH checkpoint; never published.
    session_id: int | None = None
