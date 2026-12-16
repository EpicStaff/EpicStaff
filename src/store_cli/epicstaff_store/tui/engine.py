"""What the terminal UI runs without a screen: following a build's market check, and packing a
plugin then verifying the package.

Both run the same commands as the command line (`cli.invoke.invoke`, or any `Runner`), read their
JSON results, and hold no business logic: what a command does, and whether it may, is the
command's.

- `watch` follows a result whose field is still in a waiting state (a build being checked): it
  waits 5 seconds, then asks again, the wait doubling to 30. A market that says try later
  (unreachable, a 5xx, a 429: exit 7) does not end the watch: the last state seen stays, and it
  is asked again after its `retry_after`, or the next wait when it names none. Anything else that
  fails ends it. A person leaving (`stopped`) is noticed within a second.
- `pack_and_verify` packs, then verifies the package as EpicStaff would install it: a package
  whose verification fails is a failed pack, never one to upload.
- `Debounce` lets a repeated key (ctrl+r) act once in a while.
"""

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from epicstaff_store.cli.events import Listener
from epicstaff_store.cli.invoke import CommandResult
from epicstaff_store.cli.market_service.client import retry_after_seconds
from epicstaff_store.cli.market_service.confirm import Person
from epicstaff_store.cli.market_service.uploads import PASSING_STATES, REFUSED_STATES
from epicstaff_store.cli.output import EXIT_TRY_LATER


class Runner(Protocol):
    def __call__(
        self,
        command_line: Sequence[str],
        *,
        person: Person | None = None,
        listener: Listener | None = None,
        return_view: str | None = None,
        reads: str | None = None,
    ) -> CommandResult: ...


@dataclass(frozen=True)
class Watch:
    """Ask again while `field` of the result is one of `waiting`."""

    field: str
    waiting: frozenset[str]
    refused: frozenset[str] = frozenset()
    """Values that end the watch as a failure (a failed or rejected build)."""
    first_seconds: float = 5.0
    max_seconds: float = 30.0

    def waits(self, result: CommandResult) -> bool:
        return result.ok and lookup(result.data, self.field) in self.waiting


BUILD_CHECK = Watch(field="state", waiting=PASSING_STATES, refused=REFUSED_STATES)
"""A build in the market check: verifying, then checking, until it is ready, failed or
rejected."""


def still_checked(state: Any) -> bool:
    """Whether a build last seen in `state` is still in the market check: watching it is
    resumed only then (not once it is ready, failed, rejected or submitted)."""
    return state in BUILD_CHECK.waiting


def watch(
    ask: Callable[[], CommandResult],
    first: CommandResult,
    rule: Watch,
    *,
    listener: Listener | None = None,
    stopped: Callable[[], bool] = lambda: False,
    seen: Callable[[CommandResult], None] | None = None,
) -> CommandResult:
    """Follow `first` with `ask` until its field leaves the waiting states, a request fails
    other than with try later, or `stopped` says the person left; the last result. `seen` gets
    every new result as it comes."""
    delay = rule.first_seconds
    result = first
    while rule.waits(result):
        if not _waited(delay, stopped):
            break
        latest = ask()
        delay = min(delay * 2, rule.max_seconds)
        if latest.exit_code != EXIT_TRY_LATER:
            result = latest
            if seen is not None:
                seen(result)
            continue
        retry_after = retry_after_seconds((latest.error or {}).get("retry_after"))
        if retry_after is not None and retry_after > delay:
            delay = float(retry_after)
        if listener is not None:
            message = latest.message or "the market cannot answer now"
            listener({"event": "note", "message": f"{message}; asking again in {delay:g} s"})
    return result


@dataclass(frozen=True)
class Packed:
    pack: CommandResult
    verify: CommandResult | None

    @property
    def ok(self) -> bool:
        return self.pack.ok and self.verify is not None and self.verify.ok

    @property
    def path(self) -> str | None:
        """The package to upload: only one that packed and verified."""
        path = lookup(self.pack.data, "path") if self.ok else None
        return path if isinstance(path, str) else None

    @property
    def failure(self) -> CommandResult | None:
        if not self.pack.ok or self.verify is None:
            return self.pack
        return None if self.verify.ok else self.verify


def pack_and_verify(
    runner: Runner,
    pack_command: Sequence[str],
    *,
    person: Person | None = None,
    listener: Listener | None = None,
) -> Packed:
    """Pack, then verify the package it wrote."""
    packed = runner(pack_command, person=person, listener=listener)
    path = lookup(packed.data, "path") if packed.ok else None
    if not isinstance(path, str):
        return Packed(packed, None)
    return Packed(packed, runner(["verify", path], person=person, listener=listener))


class Debounce:
    """One start per `seconds`: `ready` is False within `seconds` of the last `started`. Asking
    does not start the window; only what actually started (a read sent) does."""

    def __init__(self, seconds: float, clock: Callable[[], float] = time.monotonic):
        self._seconds = seconds
        self._clock = clock
        self._last: float | None = None

    def ready(self) -> bool:
        return self._last is None or self._clock() - self._last >= self._seconds

    def started(self) -> None:
        self._last = self._clock()


def lookup(data: Any, path: str) -> Any:
    """`data`'s field at a dotted path (`account.kind`); `""` is `data` itself."""
    value = data
    for part in path.split(".") if path else ():
        if not isinstance(value, Mapping):
            return None
        value = value.get(part)
    return value


def _waited(seconds: float, stopped: Callable[[], bool]) -> bool:
    """Wait `seconds`, a second at a time so a person leaving is noticed; whether it was waited
    to the end."""
    waited = 0.0
    while waited < seconds:
        if stopped():
            return False
        time.sleep(min(1.0, seconds - waited))
        waited += 1.0
    return not stopped()
