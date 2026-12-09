"""Whether market connections check TLS certificates: the one place that decides it.

A developer reaching a market behind a private certificate authority (a dev server) turns the
checks off for one run: `--insecure` on a `market` command (or before it), `epicstaff-plugin
--insecure` for the terminal UI, or `EPICSTAFF_PLUGIN_INSECURE=1` (`true`, `yes`). It is never stored, so every
run opts in again, and every run that connects says so once (`warning`).
"""

import contextlib
import os
import sys
from collections.abc import Callable, Iterator
from contextvars import ContextVar

INSECURE_ENVIRONMENT_VARIABLE = "EPICSTAFF_PLUGIN_INSECURE"
INSECURE_OPTION = "--insecure"
_TRUE = frozenset({"1", "true", "yes"})

_asked: ContextVar[bool] = ContextVar("insecure_asked", default=False)
_say: ContextVar[Callable[[str], None] | None] = ContextVar("insecure_say", default=None)
_warned: ContextVar[bool] = ContextVar("insecure_warned", default=False)
_launched_insecure = False
"""`epicstaff-plugin --insecure` opened the terminal UI: every command it runs, on any thread."""


def insecure() -> bool:
    """Whether this run skips certificate checks: `--insecure`, or the environment variable."""
    value = os.environ.get(INSECURE_ENVIRONMENT_VARIABLE, "").strip().lower()
    return _asked.get() or _launched_insecure or value in _TRUE


def launch_insecure() -> None:
    """`epicstaff-plugin --insecure` opens the terminal UI: checks off for this process, as the
    environment variable turns them off; nothing is stored."""
    global _launched_insecure
    _launched_insecure = True


def warning(origin: str) -> str:
    return (
        f"warning: TLS certificate checks are off ({INSECURE_OPTION} / "
        f"{INSECURE_ENVIRONMENT_VARIABLE}); anyone between you and {origin} can read and change "
        "this traffic"
    )


@contextlib.contextmanager
def run(*, asked: bool, say: Callable[[str], None]) -> Iterator[None]:
    """One command's run: `asked` is its `--insecure`; `say` tells the person (a `note`)."""
    tokens = (_asked.set(asked), _say.set(say), _warned.set(False))
    try:
        yield
    finally:
        _warned.reset(tokens[2])
        _say.reset(tokens[1])
        _asked.reset(tokens[0])


def verify(origin: str) -> bool:
    """httpx's `verify` for a connection to `origin`: False when the checks are off, said once
    per run."""
    if not insecure():
        return True
    if not _warned.get():
        _warned.set(True)
        say = _say.get()
        if say is not None:
            say(warning(origin))
        else:
            print(warning(origin), file=sys.stderr)
    return False
