"""Run one `epicstaff-store` command in this process, as the terminal UI does.

The command line is parsed by the same parser and run by the same handler as from a shell, in
`--json` mode, so the result is exactly what `--json` prints: the `data` of a success, or the
`error` and exit code of a failure (`CommandResult`). Nothing is printed: each progress event
goes to `listener` as the object its JSON line would hold, and what `pip` writes while `pack
--download-wheels` runs arrives there as `note` events.

What a person must type (a password, a code, an e-mail) is asked through `person`
(`market_service.confirm.Person`), never read from a stream: standard input is empty while the
command runs, so nothing can read the terminal the UI draws on. Without a person such a command
ends with exit 6, as with `--no-input`.

One command runs at a time: a command changes process-wide state (standard input, the
credentials file) for as long as it runs.

Two things only a caller in this process can ask of a market command, never its command line:
`return_view`, the view each of its writes asks the market to answer with, and `reads`, whether
its reads are kept in the view cache (`market_service.call`).
"""

import io
import os
import sys
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from epicstaff_store.cli import market_service
from epicstaff_store.cli.events import Events, Listener
from epicstaff_store.cli.main import CommandLineRefusedError, build_parser, local_handler
from epicstaff_store.cli.market_service.call import READS, RETURN_VIEW, Call, Done, execute
from epicstaff_store.cli.market_service.confirm import Person
from epicstaff_store.cli.output import (
    EXIT_OK,
    EXIT_USAGE,
    USAGE,
    CommandError,
    Output,
    command_failure,
)

_ONE_AT_A_TIME = threading.Lock()


@dataclass(frozen=True)
class CommandResult:
    """What a command ended with: its `--json` document, as data."""

    command_line: tuple[str, ...]
    exit_code: int
    data: Any = None
    error: Mapping[str, Any] | None = None
    """`code`, `message`, `status`, `retry_after` and `details`, as `--json` prints them."""

    @property
    def ok(self) -> bool:
        return self.exit_code == EXIT_OK

    @property
    def code(self) -> str | None:
        return self.error.get("code") if self.error is not None else None

    @property
    def message(self) -> str:
        return str(self.error.get("message") or "") if self.error is not None else ""


def invoke(
    command_line: Sequence[str],
    *,
    person: Person | None = None,
    listener: Listener | None = None,
    return_view: str | None = None,
    reads: str | None = None,
) -> CommandResult:
    """Run `epicstaff-store <command_line>` here and return how it ended. Never raises for
    anything the command does. `return_view` and `reads`: as `market_service.call` takes them."""
    words = tuple(command_line)
    with _ONE_AT_A_TIME, _empty_standard_input():
        try:
            arguments = build_parser(raise_errors=True).parse_args(list(words))
        except CommandLineRefusedError as refused:
            return _failed(
                words,
                CommandError(
                    str(refused),
                    code=USAGE.name,
                    exit_code=EXIT_USAGE,
                    details={"usage": refused.usage},
                ),
            )
        except SystemExit:
            return _failed(
                words, CommandError("not a command", code=USAGE.name, exit_code=EXIT_USAGE)
            )
        arguments.command_line = list(words)
        arguments.person = person
        setattr(arguments, RETURN_VIEW, return_view)
        setattr(arguments, READS, reads)
        events = Events(json_mode=True, listener=listener or _ignored)
        output = Output(json_mode=True, events=events)
        with _child_output_as_notes(output):
            try:
                data = _run(arguments, output)
            except Done as done:
                if done.exit_code != EXIT_OK:
                    return _failed(words, done.failure())
                data = done.data
            # Every way a command can end becomes its result, as `--json` makes it one document.
            except (Exception, KeyboardInterrupt) as error:
                return _failed(words, command_failure(error, output.warnings))
    return CommandResult(words, EXIT_OK, data=data)


def _run(arguments: Any, output: Output) -> Any:
    if arguments.command == "market" and market_service.handles(arguments):
        handler = market_service.local_handler(arguments)
        if handler is None:
            return execute(Call(arguments, output))
        return handler(output)
    return local_handler(arguments)(output)


def _ignored(event: dict[str, Any]) -> None:
    """No listener: the events are dropped, as a person who does not watch them would."""


def _failed(words: tuple[str, ...], error: CommandError) -> CommandResult:
    envelope = error.envelope()
    return CommandResult(words, envelope["exit_code"], error=envelope["error"])


@contextmanager
def _empty_standard_input() -> Iterator[None]:
    """Standard input holds nothing while the command runs: `--token-stdin` or `--challenge -`
    read an empty text, never the keys a person presses in the UI."""
    saved = sys.stdin
    sys.stdin = io.TextIOWrapper(io.BytesIO(b""), encoding="utf-8")
    try:
        yield
    finally:
        sys.stdin = saved


@contextmanager
def _child_output_as_notes(output: Output) -> Iterator[None]:
    """What a child process writes reaches the listener as `note` events, line by line, instead
    of the terminal the UI draws on."""
    read_end, write_end = os.pipe()
    reader = threading.Thread(
        target=_forward_lines, args=(read_end, output.note), name="child-output", daemon=True
    )
    reader.start()
    output.child_output = write_end
    try:
        yield
    finally:
        output.child_output = None
        os.close(write_end)
        reader.join()
        os.close(read_end)


def _forward_lines(descriptor: int, note: Callable[[str], None]) -> None:
    """Read the pipe to its end whatever happens to the notes: a child whose output is no longer
    read blocks once the pipe is full, and the command waiting on it never ends."""
    forwarding = True
    with open(descriptor, "rb", buffering=0, closefd=False) as stream:
        for raw in iter(stream.readline, b""):
            line = raw.decode("utf-8", errors="replace").rstrip()
            if not (forwarding and line):
                continue
            try:
                note(line)
            except Exception:  # the listener's fault (its screen closed): drain the rest unread
                forwarding = False
