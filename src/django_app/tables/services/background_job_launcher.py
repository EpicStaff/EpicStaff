"""Running the background management commands as forked children of one process.

The launcher process loads Django once and forks a child for each command. A child shares
the memory the launcher loaded until it writes to it, so it holds only what it creates
itself instead of a copy of Django of its own.
"""

import os
import signal
import sys
import time
from collections.abc import Callable, Iterable, Sequence
from typing import NoReturn

import redis
from django.core.management import call_command
from utils.logger import logger

# The first restart of a failed command waits this long; each further failure in a row
# doubles the wait, up to the maximum.
INITIAL_RESTART_DELAY_SECONDS = 1
MAX_RESTART_DELAY_SECONDS = 30
# A command that ran this long before it failed starts over from the initial delay.
RESTART_DELAY_RESET_AFTER_SECONDS = 60

PENDING_BATCH_SIZE = 100

STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT)

# A management command name followed by its arguments, as on the manage.py command line.
BackgroundCommand = tuple[str, ...]


def move_pending_entries(
    redis_client: redis.Redis,
    streams_and_groups: Iterable[tuple[str, str]],
    *,
    from_consumer: str,
    to_consumer: str,
) -> int:
    """Hand the entries pending under `from_consumer` to `to_consumer`, then delete `from_consumer`.

    A stream request consumer serves only the entries pending under its own name, so entries
    a consumer under another name left unacknowledged would otherwise never run. A group
    that does not exist yet has nothing pending and is skipped.

    Returns:
        How many entries moved.
    """
    if from_consumer == to_consumer:
        return 0
    moved = 0
    for stream, group in streams_and_groups:
        if not _group_exists(redis_client, stream, group):
            continue
        # Each batch leaves from_consumer's pending list: XCLAIM moves an entry and, since
        # Redis 7, drops one trimmed from the stream, so the loop ends.
        while pending := redis_client.xpending_range(
            stream,
            group,
            min="-",
            max="+",
            count=PENDING_BATCH_SIZE,
            consumername=from_consumer,
        ):
            entry_ids = [entry["message_id"] for entry in pending]
            claimed = redis_client.xclaim(
                stream, group, to_consumer, min_idle_time=0, message_ids=entry_ids, justid=True
            )
            moved += len(claimed)
        redis_client.xgroup_delconsumer(stream, group, from_consumer)
    if moved:
        logger.info(
            "Moved {} pending stream entries from {} to {}", moved, from_consumer, to_consumer
        )
    return moved


def _group_exists(redis_client: redis.Redis, stream: str, group: str) -> bool:
    if not redis_client.exists(stream):
        return False
    return any(info["name"] == group for info in redis_client.xinfo_groups(stream))


class BackgroundJobLauncher:
    """Runs each background command in a forked child and starts a failed one again.

    A command that returns is not started again: a background command returns only when it
    has nothing to do in this deployment (the plugin market sync with plugins off). A
    command that raises or is killed starts again after a delay that doubles with each
    failure in a row. A stop signal passes to every child.
    """

    def __init__(
        self,
        commands: Sequence[BackgroundCommand],
        *,
        run_command: Callable[..., object] = call_command,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._commands = commands
        self._run_command = run_command
        self._sleep = sleep
        self._clock = clock
        # Child process id -> its command and when the command itself started.
        self._children: dict[int, tuple[BackgroundCommand, float]] = {}
        self._restart_delays: dict[BackgroundCommand, float] = {}
        self._stopping = False

    def supervise(self) -> None:
        """Start every command and keep the failed ones running; return once no child is left.

        Children are left running only after a stop signal, which ends each of them.
        """
        previous_handlers = {
            stop_signal: signal.signal(stop_signal, self._stop) for stop_signal in STOP_SIGNALS
        }
        try:
            for command in self._commands:
                self._start(command, delay=0)
            while self._children:
                process_id, wait_status = os.wait()
                command, started_at = self._children.pop(process_id)
                exit_code = os.waitstatus_to_exitcode(wait_status)
                if self._stopping:
                    continue
                if exit_code == 0:
                    logger.info("Background command {} returned; not starting it again", command)
                    continue
                delay = self._next_restart_delay(command, self._clock() - started_at)
                logger.warning(
                    "Background command {} exited with {}, starting it again in {}s",
                    command,
                    exit_code,
                    delay,
                )
                self._start(command, delay)
        finally:
            for stop_signal, handler in previous_handlers.items():
                signal.signal(stop_signal, handler)

    def _start(self, command: BackgroundCommand, delay: float) -> None:
        # Blocked from before the fork until the child is recorded: a stop signal arriving
        # in between would miss this child, and one arriving in the child before it drops
        # the launcher's handler would run that handler there.
        signal.pthread_sigmask(signal.SIG_BLOCK, STOP_SIGNALS)
        try:
            if self._stopping:
                return
            process_id = os.fork()
            if process_id == 0:
                self._run_child(command, delay)
            # The child sleeps the delay first; the run that counts starts after it.
            self._children[process_id] = (command, self._clock() + delay)
        finally:
            signal.pthread_sigmask(signal.SIG_UNBLOCK, STOP_SIGNALS)

    def _run_child(self, command: BackgroundCommand, delay: float) -> NoReturn:
        for stop_signal in STOP_SIGNALS:
            signal.signal(stop_signal, signal.SIG_DFL)
        signal.pthread_sigmask(signal.SIG_UNBLOCK, STOP_SIGNALS)
        exit_code = 1
        try:
            # Waiting here rather than in the launcher keeps the launcher free to reap other
            # children and to pass on a stop signal at once.
            self._sleep(delay)
            self._run_command(*command)
            exit_code = 0
        # Everything, SystemExit included: the child must reach os._exit and never return
        # into the launcher's loop, where it would start forking children of its own.
        except BaseException:
            logger.exception("Background command {} failed", command)
        finally:
            # os._exit skips flushing, and the logger writes to stdout.
            sys.stdout.flush()
            sys.stderr.flush()
            os._exit(exit_code)

    def _next_restart_delay(self, command: BackgroundCommand, run_seconds: float) -> float:
        previous_delay = self._restart_delays.get(command)
        if previous_delay is None or run_seconds >= RESTART_DELAY_RESET_AFTER_SECONDS:
            delay = INITIAL_RESTART_DELAY_SECONDS
        else:
            delay = min(previous_delay * 2, MAX_RESTART_DELAY_SECONDS)
        self._restart_delays[command] = delay
        return delay

    def _stop(self, signal_number: int, frame: object) -> None:
        self._stopping = True
        for process_id in self._children:
            os.kill(process_id, signal.SIGTERM)
