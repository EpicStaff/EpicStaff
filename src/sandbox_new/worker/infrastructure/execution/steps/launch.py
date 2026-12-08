"""Runs the wrapped code in a confined subprocess and captures its streams.

Spawns the child under the launcher (which applies the Landlock/seccomp plan),
dropped to ``sandboxuser`` and in its own session so a timeout can kill the whole
process group. Records raw ``stdout``/``stderr``/``returncode`` on the context; the
capture step reads the result file and scrubs secrets afterwards. stderr is only ever
what the child wrote. A timeout fails the run as ``timed_out`` with return code 124,
and a restriction the launcher could not apply fails it as ``isolation_unavailable``;
which one, and anything only an operator can act on, goes to the log. Nothing here
raises: a failure to launch surfaces as a failed context.

The launcher reports a refusal on a pipe this step creates and alone reads, never
through the child's exit code or output: the job's code can forge those, but not a
refusal of its own run, since the pipe is closed on exec before the code takes over.
That holds as long as the job's code cannot reach this step's read end either -- see
the launcher for the one setup (no privilege drop and no Landlock) where it can.

The timeout a run gets is decided here by ``effective_timeout``, not by the caller: the
per-job value is a request, bounded by the deployment's configured minimum and maximum.
"""

import asyncio
import builtins
import json
import os
import signal
import sys
from pathlib import Path

from common.failure_codes import SandboxFailureCode
from loguru import logger
from src.shared.bench_log import BENCH_LEVEL

from worker.application.context import ExecutionContext
from worker.domain.enums import NetworkPolicy
from worker.domain.models import IsolationPlan
from worker.infrastructure.execution.privileges import privilege_drop_kwargs

__all__ = ["LaunchStep", "effective_timeout"]

# Referenced by path, never imported: launcher.py must run as a script so its
# flat ``import landlock`` resolves against its own directory on sys.path.
LAUNCHER_PATH = Path(__file__).parents[2] / "isolation" / "launcher.py"

# The most the launcher writes to its status pipe: a stage and an exception class name.
_STATUS_READ_BYTES = 256

# What the launcher may report from its isolation stage that means the kernel could not
# give the run the isolation it needs: its own refusals, and the OSError (or the
# errno-specific subclass Python raises for it) of a Landlock syscall. Anything else --
# a plan it could not read, an execv that failed, an error not on this list -- is the
# sandbox's own failure.
_ISOLATION_REFUSALS = frozenset(
    {
        "LandlockUnavailableError",
        "LandlockNetworkUnavailableError",
        "LandlockSignalIsolationUnavailableError",
        "SeccompUnavailableError",
    }
    | {
        name
        for name, value in vars(builtins).items()
        if isinstance(value, type) and issubclass(value, OSError)
    }
)

# Bound the post-kill wait for communicate() to drain the pipes. A grandchild
# that escaped the process group could still hold a pipe's write end open, which
# would keep communicate() from ever seeing EOF; without this bound that hangs.
_TIMEOUT_DRAIN_GRACE_SECONDS = 5


def effective_timeout(
    requested: float | None, *, default: float, minimum: float, maximum: float | None
) -> float:
    """Return the timeout to actually run with, in seconds.

    The requested value reaches the sandbox from a python tool's configuration and is
    untrusted, so ``maximum`` is the security bound it is capped at (None there means no
    upper limit) and ``minimum`` keeps a too-small value from killing every run before it
    starts. ``default`` only fills in a request that carries no timeout of its own.
    """
    timeout = default if requested is None else max(requested, minimum)
    if maximum is None:
        return timeout
    return min(timeout, maximum)


class LaunchStep:
    def __init__(self, *, default_timeout: float, min_timeout: float, max_timeout: float | None):
        self._default_timeout = default_timeout
        self._min_timeout = min_timeout
        self._max_timeout = max_timeout

    async def __call__(self, context: ExecutionContext) -> None:
        isolation = context.isolation
        timeout = effective_timeout(
            context.job.timeout,
            default=self._default_timeout,
            minimum=self._min_timeout,
            maximum=self._max_timeout,
        )

        env = dict(context.env)
        self._apply_network_marker(env, isolation)

        job = context.job
        status_read_fd = status_write_fd = None
        try:
            if self._uses_launcher(isolation):
                status_read_fd, status_write_fd = os.pipe()
            argv = self._build_argv(
                isolation=isolation,
                python_executable=context.python_executable,
                code_path=context.code_path,
                status_fd=status_write_fd,
            )
            logger.log(
                BENCH_LEVEL,
                "bench {checkpoint}",
                checkpoint="exec_launched",
                session_id=job.session_id,
                execution_id=job.execution_id,
            )
            process = await asyncio.create_subprocess_exec(
                *argv,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                cwd=str(context.work_dir),
                start_new_session=True,
                pass_fds=() if status_write_fd is None else (status_write_fd,),
                **privilege_drop_kwargs(),
            )
            # Only the launcher may hold the write end; with this copy closed, the pipe
            # reaches end-of-file once the launcher has closed it or exited.
            if status_write_fd is not None:
                os.close(status_write_fd)
                status_write_fd = None

            comm_task = asyncio.ensure_future(process.communicate())
            done, _ = await asyncio.wait({comm_task}, timeout=timeout)

            timed_out = comm_task not in done
            if timed_out:
                await self._capture_timeout(context, process, comm_task, timeout)
            else:
                stdout_bytes, stderr_bytes = comm_task.result()
                context.stdout = stdout_bytes.decode("utf-8", errors="replace")
                context.stderr = stderr_bytes.decode("utf-8", errors="replace")
                context.returncode = process.returncode
                refusal = None if status_read_fd is None else _read_refusal(status_read_fd)
                if refusal is not None:
                    stage, _, error_name = refusal.partition(" ")
                    logger.error(
                        "Launcher stopped execution {} at its {} stage with {}; the job's "
                        "code was not run.",
                        job.execution_id,
                        stage,
                        error_name,
                    )
                    context.fail(_launcher_failure(stage, error_name))
        finally:
            for descriptor in (status_read_fd, status_write_fd):
                if descriptor is not None:
                    os.close(descriptor)
        logger.log(
            BENCH_LEVEL,
            "bench {checkpoint}",
            checkpoint="exec_exited",
            session_id=job.session_id,
            execution_id=job.execution_id,
            returncode=context.returncode,
            timed_out=timed_out,
        )

    @staticmethod
    def _apply_network_marker(env: dict[str, str], isolation: IsolationPlan) -> None:
        # Lets the wrapped code's preamble tell a genuine network denial apart
        # from an unrelated Landlock filesystem EACCES and pick the right wording.
        if isolation.network.policy is NetworkPolicy.BLOCK_ALL:
            env["SANDBOX_NETWORK_BLOCKED"] = "all"
        elif isolation.network.policy is NetworkPolicy.ALLOW_PORTS:
            env["SANDBOX_NETWORK_BLOCKED"] = "storage_only"

    @staticmethod
    def _uses_launcher(isolation: IsolationPlan) -> bool:
        return isolation.landlock_abi >= 1 or isolation.network.policy is NetworkPolicy.BLOCK_ALL

    @classmethod
    def _build_argv(
        cls,
        *,
        isolation: IsolationPlan,
        python_executable: Path,
        code_path: Path,
        status_fd: int | None,
    ) -> list[str]:
        """The child's argv: the code itself, or the code under the launcher.

        `status_fd` is the launcher's status pipe; unused when there is no launcher.
        """
        argv = [str(python_executable), str(code_path)]
        if not cls._uses_launcher(isolation):
            return argv

        jail = None
        if isolation.jail is not None:
            jail = {
                "read_write": list(isolation.jail.read_write),
                "read_only": list(isolation.jail.read_only),
                "read_exec": list(isolation.jail.read_exec),
            }

        if isolation.network.policy is NetworkPolicy.BLOCK_ALL:
            network = {"mode": "block_all"}
        elif isolation.network.policy is NetworkPolicy.ALLOW_PORTS:
            network = {"mode": "allow_ports", "ports": list(isolation.network.allowed_tcp_ports)}
        else:
            network = {"mode": "unrestricted"}

        plan = {
            "jail": jail,
            "network": network,
            "isolate_signals": isolation.isolate_signals,
        }
        return [sys.executable, str(LAUNCHER_PATH), str(status_fd), json.dumps(plan), *argv]

    async def _capture_timeout(
        self,
        context: ExecutionContext,
        process: asyncio.subprocess.Process,
        comm_task: asyncio.Task,
        timeout: float,
    ) -> None:
        """Terminate a hung execution and fail the run as timed out.

        stderr keeps only what the child wrote before it was stopped. A child that could
        not be killed is the operator's business: `_kill_process_tree` logs it.
        """
        execution_id = context.job.execution_id
        # WARNING, not ERROR: a timeout is usually the job's own code, not the sandbox.
        logger.warning(
            "Execution {} exceeded {} seconds; killing process tree.",
            execution_id,
            f"{timeout:g}",
        )

        killed = _kill_process_tree(process, execution_id=execution_id)

        stdout_bytes, stderr_bytes = b"", b""
        if killed:
            done, _ = await asyncio.wait({comm_task}, timeout=_TIMEOUT_DRAIN_GRACE_SECONDS)
            if comm_task in done:
                try:
                    stdout_bytes, stderr_bytes = comm_task.result()
                except Exception:
                    logger.exception(
                        "Failed to drain partial output for timed-out execution {}",
                        execution_id,
                    )
            else:
                comm_task.cancel()
                logger.warning(
                    "Could not recover partial output for timed-out execution {} within "
                    "{} seconds; a grandchild may still hold a pipe open.",
                    execution_id,
                    _TIMEOUT_DRAIN_GRACE_SECONDS,
                )
        else:
            comm_task.cancel()

        context.stdout = stdout_bytes.decode("utf-8", errors="replace")
        context.stderr = stderr_bytes.decode("utf-8", errors="replace")
        context.fail(SandboxFailureCode.TIMED_OUT, returncode=124)


def _kill_process_tree(process: asyncio.subprocess.Process, execution_id: str) -> bool:
    """Kill a timed-out execution and every child it spawned."""
    try:
        os.killpg(os.getpgid(process.pid), signal.SIGKILL)
        return True
    except ProcessLookupError:
        return True
    except (AttributeError, OSError):
        pass

    try:
        process.kill()
        return True
    except ProcessLookupError:
        return True
    except OSError as kill_error:
        logger.error(
            "Could not signal timed-out execution {}: {}. It may still be running; the "
            "container is likely missing CAP_KILL.",
            execution_id,
            kill_error,
        )
        return False


def _read_refusal(status_read_fd: int) -> str | None:
    """The restriction the launcher reported it could not apply, or None if it ran the code.

    Called once the child has exited, when every write end is already closed: the
    launcher closes its own before handing over to the job's code, which never holds
    one. The read does not block all the same, so a broken assumption here shows up
    as "not refused" rather than as a hung worker.
    """
    os.set_blocking(status_read_fd, False)
    try:
        reported = os.read(status_read_fd, _STATUS_READ_BYTES)
    except BlockingIOError:
        return None
    return reported.decode("ascii", errors="replace") or None


def _launcher_failure(stage: str, error_name: str) -> SandboxFailureCode:
    """The run's failure for what the launcher reported; see `_ISOLATION_REFUSALS`."""
    if stage == "isolation" and error_name in _ISOLATION_REFUSALS:
        return SandboxFailureCode.ISOLATION_UNAVAILABLE
    return SandboxFailureCode.SERVER_ERROR
