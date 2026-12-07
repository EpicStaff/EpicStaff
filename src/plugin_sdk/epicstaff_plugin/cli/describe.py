"""`epicstaff-plugin describe`: every command as an agent needs to know it.

The commands and their arguments (flags, required, kinds, choices, defaults, prompts) are read
from the parser itself, so they cannot drift from what the parser accepts. The rest is declared by
hand beside each command and can drift: the fields of its `data`, `network` and `needs_person`
(`command_info.describe_as`), and its events (`events.EVENT_KINDS`). Tests pin the `data` fields
against what the commands print.

`describe --json` is one document: the rules every command follows (output, prompts, exit codes,
error, warning and event codes) and each command with its help, arguments, whether it uses the
network, whether it may need a person (exit 6), its events and the fields of its `data`.
`describe --guide` prints the guide for agents shipped with this package (`AGENTS.md`).
"""

import argparse
import importlib.metadata
import importlib.resources
from pathlib import Path
from typing import Any

from epicstaff_plugin.cli.command_info import MARKET_ANSWER, NEVER, info_of
from epicstaff_plugin.cli.development import development_port
from epicstaff_plugin.cli.events import EVENT_KINDS
from epicstaff_plugin.cli.human import key_values, table
from epicstaff_plugin.cli.market import valid_for_days
from epicstaff_plugin.cli.market_service.call import positive_number, wait_minutes
from epicstaff_plugin.cli.market_service.render import MARKET_SERVICE_ERROR_CODES
from epicstaff_plugin.cli.output import (
    ERROR_CODES,
    EXIT_CODES,
    NO_INPUT_OPTION,
    OUTPUT_ENVIRONMENT_VARIABLE,
    WARNING_CODES,
    Output,
    UsageError,
)
from epicstaff_plugin.cli.prompts import (
    CI_ENVIRONMENT_VARIABLE,
    SECRET,
    is_required,
    multiple,
    prompt_of,
    subcommands_of,
)

DESCRIBE_FORMAT = 1
"""Raised only when an agent could not read a newer document; fields are added freely."""
DISTRIBUTION = "epicstaff-plugin"
PROGRAM = "epicstaff-plugin"
GUIDE_FILE_NAME = "AGENTS.md"
NUMBER_TYPES = (int, positive_number, valid_for_days, wait_minutes, development_port)
PROMPT_RULES = (
    f"a required value left out is asked for at the terminal, unless {NO_INPUT_OPTION}, --json, "
    f"{OUTPUT_ENVIRONMENT_VARIABLE}=json, a non-empty {CI_ENVIRONMENT_VARIABLE} or a standard "
    "input that is not a terminal: then it is a usage error (exit 2) and nothing waits; a "
    "password or a code is never read from standard input: without a terminal it is exit 6"
)


def describe(parser: argparse.ArgumentParser, guide: bool, output: Output) -> dict[str, Any]:
    """The description (or the guide), the `data` of `--json`.

    Raises:
        UsageError: The guide is not installed with this package.
    """
    if guide:
        text = guide_text()
        if not output.json_mode:
            print(text, end="" if text.endswith("\n") else "\n")
        return {"guide": text}
    document = description(parser)
    if not output.json_mode:
        output.lines(overview_lines(document, output))
    return document


def guide_text() -> str:
    try:
        return (
            importlib.resources.files("epicstaff_plugin.cli")
            .joinpath(GUIDE_FILE_NAME)
            .read_text(encoding="utf-8")
        )
    except (FileNotFoundError, OSError) as error:
        raise UsageError(f"the guide for agents is not installed: {error}") from None


def description(parser: argparse.ArgumentParser) -> dict[str, Any]:
    return {
        "program": PROGRAM,
        "version": _version(),
        "format": DESCRIBE_FORMAT,
        "output": {
            "json_option": "--json",
            "environment_variable": f"{OUTPUT_ENVIRONMENT_VARIABLE}=json",
            "success": {"ok": True, "data": "<the command's data>"},
            "failure": {
                "ok": False,
                "error": ["code", "message", "status", "retry_after", "details"],
                "exit_code": "<the process's exit code>",
            },
            "events": "with --json, standard error carries one JSON object per line: "
            '{"event": "<name>", ...}; other lines come from other programs',
        },
        "prompts": PROMPT_RULES,
        "exit_codes": [{"exit_code": code, "meaning": meaning} for code, meaning in EXIT_CODES],
        "error_codes": [_code(error_code) for error_code in ERROR_CODES],
        "market_error_codes": [_code(error_code) for error_code in MARKET_SERVICE_ERROR_CODES],
        "warning_codes": [
            {"code": warning.name, "command": warning.command, "meaning": warning.meaning}
            for warning in WARNING_CODES
        ],
        "events": [
            {
                "event": kind.name,
                "fields": list(kind.fields),
                "commands": list(kind.commands),
                "meaning": kind.meaning,
            }
            for kind in EVENT_KINDS
        ],
        "commands": [
            _command(path, help_text, command) for path, help_text, command in commands_of(parser)
        ],
    }


def commands_of(
    parser: argparse.ArgumentParser, prefix: str = ""
) -> list[tuple[str, str, argparse.ArgumentParser]]:
    """Every command a person can run, a group's at any depth: its path, help and parser."""
    subcommands = subcommands_of(parser)
    if subcommands is None:
        return []
    help_of = {choice.dest: choice.help or "" for choice in subcommands._choices_actions}
    found = []
    for name, command in subcommands.choices.items():
        path = f"{prefix} {name}".strip()
        if subcommands_of(command) is None:
            found.append((path, help_of.get(name, ""), command))
        else:
            found.extend(commands_of(command, path))
    return found


def _command(path: str, help_text: str, parser: argparse.ArgumentParser) -> dict[str, Any]:
    info = info_of(parser)
    events = sorted(
        kind.name
        for kind in EVENT_KINDS
        if any(_matches(path, pattern) for pattern in kind.commands)
    )
    return {
        "command": path,
        "usage": _usage(parser),
        "help": help_text,
        "arguments": [
            _argument(action)
            for action in parser._actions
            if not isinstance(action, argparse._HelpAction)
        ],
        "network": info.network if info else False,
        "needs_person": info.person if info else NEVER,
        "events": events,
        "data": list(info.data) if info else list(MARKET_ANSWER),
    }


def _usage(parser: argparse.ArgumentParser) -> str:
    """The usage line `--help` prints, without its `usage: ` and its wrapping."""
    return " ".join(parser.format_usage().split()).removeprefix("usage: ")


def _matches(path: str, pattern: str) -> bool:
    if pattern == "*":
        return True
    if pattern.endswith(" *"):
        return path.startswith(pattern[:-1])
    return path == pattern


def _argument(action: argparse.Action) -> dict[str, Any]:
    prompt = prompt_of(action)
    takes_value = action.nargs != 0
    described: dict[str, Any] = {
        "name": action.dest,
        "flags": list(action.option_strings),
        "positional": not action.option_strings,
        "required": is_required(action),
        "kind": prompt.kind if prompt else _kind(action),
        "multiple": multiple(action) or action.nargs in ("+", "*"),
        "choices": [str(choice) for choice in action.choices] if action.choices else None,
        "default": _default(action) if takes_value else None,
        "help": action.help or "",
        "prompt": prompt.label if prompt else None,
        "secret": bool(prompt and prompt.kind == SECRET),
    }
    return described


def _kind(action: argparse.Action) -> str:
    if action.nargs == 0:
        return "flag"
    if action.choices is not None:
        return "choice"
    if action.type is Path:
        return "path"
    if action.type in NUMBER_TYPES:
        return "number"
    return "text"


def _default(action: argparse.Action) -> Any:
    default = action.default
    if default is None or default is argparse.SUPPRESS or default == []:
        return None
    if isinstance(default, Path):
        return str(default)
    if isinstance(default, str | int | float | bool):
        return default
    return None


def _code(error_code: Any) -> dict[str, Any]:
    return {
        "code": error_code.name,
        "exit_code": error_code.exit_code,
        "meaning": error_code.meaning,
    }


def _version() -> str | None:
    try:
        return importlib.metadata.version(DISTRIBUTION)
    except importlib.metadata.PackageNotFoundError:
        return None


def overview_lines(document: dict[str, Any], output: Output) -> list[str]:
    """The description for a person: one row per command, then the exit codes."""
    style = output.style
    rows = []
    for command in document["commands"]:
        required = [
            argument["flags"][0] if argument["flags"] else f"<{argument['name']}>"
            for argument in command["arguments"]
            if argument["required"]
        ]
        rows.append(
            [
                command["command"],
                "yes" if command["network"] else "-",
                command["needs_person"] if command["needs_person"] != NEVER else "-",
                " ".join(required) or "-",
            ]
        )
    lines = [style.bold(f"{PROGRAM} {document['version'] or ''}".rstrip()), ""]
    lines += table(["command", "network", "person", "required"], rows, style)
    lines += ["", style.bold("exit codes")]
    lines += key_values(
        [(str(code["exit_code"]), code["meaning"]) for code in document["exit_codes"]], style
    )
    lines += [
        "",
        (
            f"Every command takes --json and {NO_INPUT_OPTION}; "
            f"`{PROGRAM} <command> --help` has the details."
        ),
        (
            f"For an agent: `{PROGRAM} describe --json` (this, as data) "
            f"and `{PROGRAM} describe --guide`."
        ),
    ]
    return lines
