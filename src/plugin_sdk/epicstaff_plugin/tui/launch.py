"""When the bare `epicstaff-plugin` opens the terminal UI, and what it prints when it cannot.

The UI opens only for a person: no word on the command line at all (but `--insecure`, which turns
TLS certificate checks off for its market connections), standard input, output and
error all terminals (Textual draws on standard error), and none of `EPICSTAFF_PLUGIN_OUTPUT=json`,
a non-empty `CI`, or `TERM=dumb`. `--json` and `--no-input` are words on the command line, so
they keep it closed too. Anywhere else, an agent's pseudo-terminal included as long as one of
those is set, the bare command prints its usage and exits 2 as it always did: nothing waits.

Without Textual installed, it adds one line naming the extra to install, then does the same.
"""

import os
import sys
from collections.abc import Mapping, Sequence
from typing import TextIO

from epicstaff_plugin.cli.market_service import tls
from epicstaff_plugin.cli.output import OUTPUT_ENVIRONMENT_VARIABLE

CI_ENVIRONMENT_VARIABLE = "CI"
TEXTUAL_MODULE = "textual"
EXTRA_HINT = (
    "epicstaff-plugin: for the terminal UI, install the tui extra: "
    "pip install 'epicstaff-plugin[tui]'"
)


def terminal_ui_wanted(
    command_line: Sequence[str],
    *,
    environment: Mapping[str, str] | None = None,
    streams: Sequence[TextIO] | None = None,
) -> bool:
    """Whether this run of `epicstaff-plugin` opens the terminal UI."""
    if list(command_line) not in ([], [tls.INSECURE_OPTION]):
        return False
    environment = os.environ if environment is None else environment
    if environment.get(OUTPUT_ENVIRONMENT_VARIABLE, "").strip().lower() == "json":
        return False
    if environment.get(CI_ENVIRONMENT_VARIABLE, "").strip():
        return False
    if environment.get("TERM", "") == "dumb":
        return False
    streams = (sys.stdin, sys.stdout, sys.stderr) if streams is None else streams
    return all(_is_terminal(stream) for stream in streams)


def open_terminal_ui(command_line: Sequence[str] = ()) -> int | None:
    """Run the terminal UI and return its exit code; None, after the line naming the extra,
    when Textual is not installed. `--insecure` turns TLS certificate checks off for it."""
    if tls.INSECURE_OPTION in command_line:
        tls.launch_insecure()
    try:
        from epicstaff_plugin.tui.app import run_app
    except ImportError as error:
        if not _textual_missing(error):
            raise
        print(EXTRA_HINT, file=sys.stderr)
        return None
    return run_app()


def _textual_missing(error: ImportError) -> bool:
    name = error.name or ""
    return name == TEXTUAL_MODULE or name.startswith(f"{TEXTUAL_MODULE}.")


def _is_terminal(stream: TextIO | None) -> bool:
    try:
        return stream is not None and bool(stream.isatty())
    except (AttributeError, ValueError):
        return False
