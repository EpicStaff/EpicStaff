"""Checking a market's files in a child process under hard limits, before EpicStaff reads them.

`read_market_file` checks the signature before it parses anything, so only a holder of a pinned
key can make EpicStaff parse a file. Once the signature holds, a huge or deeply built index can
still take seconds of CPU and a lot of memory in `json.loads` and validation, which nothing can
interrupt inside the worker. So the same check runs first in `market_check_child.py`, a child
process with its own CPU, memory and wall-clock limits and without django_app's code, settings or
secrets. The parent reads only how the child ended (and the name of the file it was on); it never
uses anything the child concluded. Only once the child finished in time does the caller check the
same bytes itself and use the result.
"""

import contextlib
import json
import os
import secrets
import selectors
import signal
import subprocess
import sys
import time
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from epicstaff_plugin.contracts.market import MARKET_FILE_KINDS, MARKET_FILES
from epicstaff_plugin.signing import PublicKey
from utils.logger import logger

from plugins.exceptions import MarketError
from plugins.market.market_check_child import (
    EXIT_LIMITS_REFUSED,
    EXIT_OUT_OF_MEMORY,
    MAX_PINNED_KEYS,
)
from plugins.market.market_fetcher import FetchedMarketFiles
from plugins.models import MarketFailureCode

CHILD_SCRIPT = Path(__file__).with_name("market_check_child.py")
_MEBIBYTE = 1024 * 1024
# Well above what a real market needs: test_market_isolated_check reads a valid index near the
# 16 MiB cap within them.
CHECK_CPU_SECONDS = 30
CHECK_MEMORY_BYTES = 1024 * _MEBIBYTE
CHECK_WALL_SECONDS = 60.0
# The child writes one short line per file (its kind); nothing more of its output is read.
MAX_PROGRESS_BYTES = 64
_WRITE_CHUNK_BYTES = 64 * 1024
# The child needs no locale beyond UTF-8 and no variable of the worker: no database or Redis
# password, no Django settings module.
_CHILD_LANG = "C.UTF-8"


@dataclass(frozen=True)
class _ChildEnd:
    """How the child ended: its return code, or killed at the wall-clock limit."""

    returncode: int | None
    timed_out: bool
    progress: bytes


class IsolatedMarketCheck:
    """Run `read_market_file` over fetched files in a limited child process; raise if it went
    over a limit or crashed.

    Args:
        cpu_seconds: CPU time the child may use (RLIMIT_CPU; SIGXCPU past it).
        memory_bytes: Address space the child may map (RLIMIT_AS).
        wall_seconds: Time from start to exit, after which the child is killed.
        child_script: The script to run; tests replace it to make a child misbehave.
    """

    def __init__(
        self,
        cpu_seconds: int = CHECK_CPU_SECONDS,
        memory_bytes: int = CHECK_MEMORY_BYTES,
        wall_seconds: float = CHECK_WALL_SECONDS,
        child_script: Path = CHILD_SCRIPT,
    ):
        self._cpu_seconds = cpu_seconds
        self._memory_bytes = memory_bytes
        self._wall_seconds = wall_seconds
        self._child_script = child_script

    def check(self, files: FetchedMarketFiles, pinned_keys: list[PublicKey]) -> None:
        """Check `files` with `pinned_keys` in the child; return once it finished within limits.

        Returning says only that reading these bytes stays within the limits, not that they
        verify: the caller then reads them itself, with the same keys.

        Raises:
            MarketError: `market_over_limit`, naming the limit and the file the child was on;
                `market_sync_error` when the source pins more keys than the child reads, when
                this host refuses the child's limits, or when the child ended any other way
                (logged with its exit status under the reference the message names).
        """
        if len(pinned_keys) > MAX_PINNED_KEYS:
            raise MarketError(
                MarketFailureCode.SYNC_ERROR,
                f"This source pins {len(pinned_keys)} keys; the market check reads at most "
                f"{MAX_PINNED_KEYS}.",
            )
        header = {
            "keys": [key.to_text() for key in pinned_keys],
            "files": [
                {"kind": kind, "raw": len(fetched.raw), "signature": len(fetched.signature)}
                for kind, fetched in files.items()
            ],
        }
        chunks = [json.dumps(header).encode("ascii") + b"\n"]
        for fetched in files.values():
            chunks.extend((fetched.raw, fetched.signature))
        end = self._run(chunks)
        if not end.timed_out and end.returncode == 0:
            return
        file_name = _file_named_by(end.progress)
        if end.timed_out:
            raise _over_limit(
                f"Checking {file_name} took longer than {self._wall_seconds:g} seconds, so "
                "EpicStaff stopped it."
            )
        if end.returncode == -signal.SIGXCPU:
            raise _over_limit(
                f"Checking {file_name} used more than {self._cpu_seconds} seconds of CPU time, "
                "so EpicStaff stopped it."
            )
        if end.returncode == EXIT_OUT_OF_MEMORY:
            raise _over_limit(
                f"Checking {file_name} needed more than {self._memory_bytes // _MEBIBYTE} MiB of "
                "memory, so EpicStaff stopped it."
            )
        if end.returncode == EXIT_LIMITS_REFUSED:
            raise MarketError(
                MarketFailureCode.SYNC_ERROR,
                "The market check needs a Linux host that allows its resource limits (CPU time, "
                "memory, files); this host refused them, so nothing was checked.",
            )
        reference = secrets.token_hex(6)
        logger.error(
            "Market check child ended with status {} on {} (reference {})",
            end.returncode,
            file_name,
            reference,
        )
        if end.returncode == -signal.SIGABRT:
            # Not counted as over the memory limit: an allocation that fails inside a native
            # extension (pydantic-core) aborts, but so does any other fatal native error.
            raise MarketError(
                MarketFailureCode.SYNC_ERROR,
                f"Checking {file_name} aborted, possibly because it ran out of memory "
                f"(reference {reference}).",
            )
        raise MarketError(
            MarketFailureCode.SYNC_ERROR,
            f"Checking the market's files stopped unexpectedly (reference {reference}).",
        )

    def _run(self, chunks: list[bytes]) -> _ChildEnd:
        deadline = time.monotonic() + self._wall_seconds
        # No preexec_fn: it is unsafe in this threaded process. The child sets its own limits
        # first; its own session, set up without running Python, lets a kill reach anything it
        # started.
        process = subprocess.Popen(
            [
                sys.executable,
                "-I",
                str(self._child_script),
                str(self._cpu_seconds),
                str(self._memory_bytes),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={"PATH": os.environ.get("PATH", os.defpath), "LANG": _CHILD_LANG},
            cwd="/",
            close_fds=True,
            start_new_session=True,
        )
        try:
            if self._feed(process, chunks, deadline):
                try:
                    returncode = process.wait(timeout=max(0.0, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    pass
                else:
                    return _ChildEnd(returncode, False, _progress(process))
            _kill_session(process)
            process.wait()
            return _ChildEnd(None, True, _progress(process))
        finally:
            if process.poll() is None:
                _kill_session(process)
                process.wait()
            process.stdout.close()

    def _feed(self, process: subprocess.Popen, chunks: Iterable[bytes], deadline: float) -> bool:
        """Write `chunks` to the child's stdin and close it; False when the deadline passed
        first. A child that ended early is not an error here: its exit status says why."""
        descriptor = process.stdin.fileno()
        os.set_blocking(descriptor, False)
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(descriptor, selectors.EVENT_WRITE)
                for chunk in chunks:
                    view = memoryview(chunk)
                    while view:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            return False
                        if not selector.select(remaining):
                            continue
                        try:
                            written = os.write(descriptor, view[:_WRITE_CHUNK_BYTES])
                        except BlockingIOError:
                            continue
                        except BrokenPipeError:
                            return True
                        view = view[written:]
            return True
        finally:
            with contextlib.suppress(BrokenPipeError):
                process.stdin.close()


def _kill_session(process: subprocess.Popen) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)


def _progress(process: subprocess.Popen) -> bytes:
    """The start of what the child wrote, never more than MAX_PROGRESS_BYTES, without waiting:
    something the child started may still hold the pipe open."""
    descriptor = process.stdout.fileno()
    os.set_blocking(descriptor, False)
    try:
        return os.read(descriptor, MAX_PROGRESS_BYTES)
    except BlockingIOError:
        return b""


def _file_named_by(progress: bytes) -> str:
    """The name of the last file the child said it started; only a known kind counts."""
    lines = progress.decode("ascii", errors="replace").split("\n")
    kind = next((line for line in reversed(lines) if line in MARKET_FILE_KINDS), None)
    return MARKET_FILES[kind].name if kind is not None else "the market's files"


def _over_limit(message: str) -> MarketError:
    return MarketError(MarketFailureCode.OVER_LIMIT, message)
