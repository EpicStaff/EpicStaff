"""Run output_schema validation in a child process, off the shared event loop.

One asyncio loop serves every organization's runs on an agent replica. The
schema is org-written, and ``re`` cannot be interrupted, so validating inline
would let one slow ``pattern`` freeze every in-flight run. Each validation gets
its own child process, killed when it overruns: a pool with a shared worker
would let one org's slow pattern queue every other org's validation.

The child is a fresh interpreter running ``validation_child.py`` by path, not a
``multiprocessing`` process: fork would copy the loop and Redis connections into
the child, spawn re-imports ``__main__`` (the whole agent, litellm included) in
every child, and forkserver keeps a second copy of it in its server.
"""

from __future__ import annotations

import asyncio
import json
import sys

from app.exceptions import AgentServiceError, InvalidOutputSchemaError
from app.output import validation_child
from app.output.schema import ValidationOutcome

# The last characters of the child's stderr kept in the error for a crashed child.
_STDERR_TAIL_CHARS = 2000
# Interpreter start-up and imports, kept out of timeout_s: under CPU contention they
# can take seconds, and a legitimate schema must not fail for it. Bounded anyway so
# a child that never starts cannot hang the run.
_STARTUP_TIMEOUT_S = 30


async def validate_output(obj, schema: dict, *, timeout_s: float) -> ValidationOutcome:
    """Validate ``obj`` against ``schema`` in a child process, without blocking the loop.

    Remote ``$ref`` is never fetched; only references inside the schema resolve.

    Args:
        obj: A JSON value (parsed model output).
        timeout_s: Wall-clock budget for the validation itself (after the child
            has started), after which the child is killed.

    Raises:
        InvalidOutputSchemaError: The schema is meta-invalid or has a non-local
            ``$ref``, the schema or output is nested too deeply to check (a
            looping ``$ref`` included), or validation overran ``timeout_s``.
            None of these is retried with the LLM.
        AgentServiceError: The child process did not report ready or failed
            without a result.
    """
    payload = json.dumps([obj, schema]).encode()
    # -I: ignore PYTHON* variables and the user site; the venv's packages still load.
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        validation_child.__file__,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        try:
            ready_line = await asyncio.wait_for(process.stdout.readline(), _STARTUP_TIMEOUT_S)
        except TimeoutError:
            raise AgentServiceError(
                f"output_schema validation process did not start within {_STARTUP_TIMEOUT_S}s"
            ) from None
        if ready_line.decode(errors="replace").strip() != validation_child.READY:
            # Usually a crash during the child's imports: its stderr says why. A child
            # that already exited may have had its transport closed, and kill() on it
            # raises ProcessLookupError, so kill only one that is still running.
            if process.returncode is None:
                process.kill()
            # communicate(), not wait() + read(): wait() returns only once every pipe
            # has disconnected, and a pipe holding more unread data than the reader's
            # buffer limit is paused, so wait() would never return. communicate()
            # reads both pipes to EOF while it waits.
            _, stderr = await process.communicate()
            raise AgentServiceError(
                f"output_schema validation process did not report ready, got {ready_line[:100]!r}: "
                f"{_stderr_tail(stderr)}"
            )
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(payload), timeout_s)
        except TimeoutError:
            raise InvalidOutputSchemaError(
                f"output_schema validation exceeded {timeout_s}s; simplify the schema "
                "(e.g. its pattern / patternProperties)"
            ) from None
    finally:
        # Also reached when the awaiting run is cancelled: never leave the child running.
        if process.returncode is None:
            process.kill()
            # communicate(), for the same reason as above.
            await process.communicate()

    if process.returncode != 0:
        raise AgentServiceError(
            f"output_schema validation process failed (exit code {process.returncode}): "
            f"{_stderr_tail(stderr)}"
        )

    result = json.loads(stdout)
    if result[0] == validation_child.UNUSABLE_SCHEMA:
        raise InvalidOutputSchemaError(result[1])

    _, ok, parsed, error, repaired = result
    return ValidationOutcome(ok=ok, parsed=parsed, error=error, repaired=repaired)


def _stderr_tail(stderr: bytes) -> str:
    return stderr.decode(errors="replace")[-_STDERR_TAIL_CHARS:]
