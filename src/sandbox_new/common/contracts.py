"""Wire contracts exchanged between the manager and the worker.

These are the serialized shapes that cross the manager/worker boundary (today an
in-process queue, later a network transport). They are presentation-layer only:
the manager builds an ``ExecutionJobMessage`` when it dispatches and the worker
emits an ``ExecutionResultMessage`` when it is done. Neither type may appear in
any domain or application module -- those layers work with their own models.
"""

from typing import Any, Literal

from foundation.schemas import ErrorDetailSchema, Schema
from pydantic import Field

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
    """

    execution_ids: list[str] = Field(default_factory=list)
    guaranteed_slots: int = Field(ge=0)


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
    # channel crew alone reads. The worker never acts on it.
    reply_to_crew_channel: bool = False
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
    # Set when the sandbox failed the job itself rather than the code failing: a fixed
    # text fit to show the user, with stderr left to the code's own output.
    error: ErrorDetailSchema | None = None
    mutations: StorageMutationsMessage | None = None
    # Echoed from the job so the publisher knows which result channel this one belongs on.
    reply_to_crew_channel: bool = False
    # True only when the worker really executed the job. A job failed without running
    # (venv failed, dispatch failed, expired in the queue) keeps False, so it does not
    # count towards the drain rate admission control predicts queue waits from.
    ran: bool = False
    # The next two only feed the publisher's BENCH checkpoint; neither is published.
    session_id: int | None = None
    # Set only on a sandbox-generated failure: "venv_failed" and "dispatch_failed" from
    # the manager, "hold_timeout" from the manager for a job held past its hold deadline,
    # "overloaded" for a job that expired in its queue (either side), and "worker_lost"
    # from the manager for a job assigned to a worker run that vanished -- that one may
    # have partly or fully run before the run died.
    # Spelled out rather than imported: this module must not depend on either side of the
    # seam.
    not_run_reason: (
        Literal["venv_failed", "dispatch_failed", "hold_timeout", "worker_lost", "overloaded"]
        | None
    ) = None
