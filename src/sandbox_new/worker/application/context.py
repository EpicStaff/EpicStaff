"""The mutable working state threaded through one execution's pipeline.

Each step reads what earlier steps put here and writes what later steps need. It
also carries the outcome: once the pipeline finishes, the orchestrator reads
``returncode``/``stdout``/``stderr``/``result_data``/``failure`` off the context to build
the result. Errors are recorded here via ``fail`` rather than raised, so a failing
step ends the run cleanly instead of taking the worker down. A failure is recorded as
what failed only; the text a user reads for it is chosen where the result leaves the
sandbox.
"""

from pathlib import Path

from common.failure_codes import SandboxFailureCode
from pydantic import BaseModel, ConfigDict

from worker.domain.models import IsolationPlan, Job, StorageMutations

__all__ = ["ExecutionContext"]


class ExecutionContext(BaseModel):
    job: Job

    # Resolved by the venv and workspace steps.
    python_executable: Path | None = None
    exec_dir: Path | None = None
    home_dir: Path | None = None
    tmp_dir: Path | None = None
    work_dir: Path | None = None
    code_path: Path | None = None
    result_file_path: Path | None = None
    storage_mutations_path: Path | None = None

    # The isolation decisions for this run; set by the build-isolation-plan step.
    isolation: IsolationPlan | None = None

    # The environment handed to the child interpreter.
    env: dict[str, str] = {}
    # Values scrubbed from the output even when MASK_SECRET is off -- worker-issued
    # credentials the code author never chose to see, unlike the job's user secrets.
    # Register through mask_always(), in the step that hands the value to the child.
    # Values only: a user secret may share an env-var name with one of these, and
    # both values must be masked.
    always_masked: set[str] = set()
    # Storage changes the execution reported; published by the orchestrator.
    storage_mutations: StorageMutations | None = None

    # The outcome, filled as the run progresses.
    returncode: int | None = None
    stdout: str = ""
    stderr: str = ""
    result_data: str | None = None
    # Set when the sandbox failed the run itself; stderr keeps only the child's output.
    failure: SandboxFailureCode | None = None
    # Set once the run has reached a terminal state; the pipeline stops here.
    completed: bool = False

    model_config = ConfigDict(validate_assignment=True)

    def mask_always(self, value: str) -> None:
        """Have the orchestrator scrub `value` from the output, whatever MASK_SECRET says.

        An empty value is skipped: there is nothing to leak, and masking it would match
        nowhere anyway.
        """
        if value:
            self.always_masked.add(value)

    def complete(self) -> None:
        """Mark the run finished with whatever outcome fields are already set."""
        self.completed = True

    def fail(self, failure: SandboxFailureCode, returncode: int = 1) -> None:
        """Record why the sandbox failed the run and mark the run finished.

        Whatever the child already wrote to stderr stays there, unchanged. The cause
        behind the failure is the failing step's to log.
        """
        self.failure = failure
        self.returncode = returncode
        self.completed = True
