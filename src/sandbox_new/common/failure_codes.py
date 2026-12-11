"""The one list of codes the sandbox publishes for a job it failed itself.

Each value is the ``code`` of a published result's ``error``; a producer may tell
failures apart by it, so a value is never renamed. Both sides of the seam name their
failures with it: the worker for a run it refused or could not finish, the manager for
a job that never reached a worker or never came back. What the user reads for a code is
chosen by the manager's result publisher, and the BENCH checkpoint labels are a
separate vocabulary mapped from these codes there.

Its own module rather than ``common.contracts``: the worker's domain and both sides'
application layers name failures with it, and the wire models must stay out of those.
"""

from enum import StrEnum

__all__ = ["SandboxFailureCode"]


class SandboxFailureCode(StrEnum):
    # Failed by the worker.
    SERVER_ERROR = "server_error"
    ISOLATION_UNAVAILABLE = "isolation_unavailable"
    STORAGE_SCOPE_MISSING = "storage_scope_missing"
    VENV_MISSING = "venv_missing"
    UNSAFE_CONTROL_FILE = "unsafe_control_file"
    RESULT_TOO_LARGE = "result_too_large"
    RESULT_UNDELIVERABLE = "result_undeliverable"
    # Ran past its time limit and was stopped; usually the code itself, not the platform.
    TIMED_OUT = "timed_out"
    # Expired in a queue before it ran; either side can find it.
    OVERLOADED = "overloaded"
    # Failed by the manager.
    VENV_FAILED = "venv_failed"
    DISPATCH_FAILED = "dispatch_failed"
    HOLD_TIMEOUT = "hold_timeout"
    # Its worker run vanished; the job may have partly or fully run.
    WORKER_LOST = "worker_lost"
