"""What a market service command prints, and the exit code it ends with.

With `--json` a command prints exactly one JSON document on standard output:

    {"ok": true, "data": <the market's JSON, unchanged>}
    {"ok": false, "error": {"code", "message", "status" | null, "retry_after" | null,
                            "details" | null}, "exit_code": n}

Without it, the data is printed for a person on standard output and notes go to standard error.
Text the market answered with is printed without its control characters, so an answer cannot
drive the terminal.

Exit codes:

    0 ok
    1 refused: a 4xx none of the rows below covers, a package or rule problem, an answer from the
      market this tool cannot use; a pending action followed with --wait was rejected, failed,
      cancelled or expired, or approved but its run did not succeed
    2 usage: a bad option, a missing file
    3 outcome unknown: --wait ended before a decision
    4 sign in needed: nothing kept for the market, or a 401
    5 not permitted: forbidden, scope_missing, personal_sign_in_required, plugin_not_in_token,
      two_factor_enrollment_required, two_factor_required_for_cli_decisions
    6 a person must confirm: human_decision_required, confirmation_required, or a prompt with no
      terminal or with --no-input
    7 try later: unreachable, 5xx, 429
"""

import json
import sys
import unicodedata
from typing import Any

from epicstaff_plugin.cli.output import (
    EXIT_HUMAN_REQUIRED,
    EXIT_INVALID,
    EXIT_NOT_PERMITTED,
    EXIT_SIGN_IN,
    EXIT_TRY_LATER,
)

MAX_SHOWN_TEXT_LENGTH = 500
HUMAN_CODES = frozenset({"human_decision_required", "confirmation_required"})
NOT_PERMITTED_CODES = frozenset(
    {
        "forbidden",
        "scope_missing",
        "personal_sign_in_required",
        "plugin_not_in_token",
        "two_factor_enrollment_required",
        "two_factor_required_for_cli_decisions",
    }
)
HUMAN_CONFIRMATION_REQUIRED = "human_confirmation_required"
"""The code of exit 6 when this tool, not the market, needed a person at a terminal."""


class CommandError(Exception):
    """A command ended without its result: the market refused, or something stood in the way."""

    def __init__(
        self,
        message: str,
        *,
        code: str,
        exit_code: int,
        status: int | None = None,
        retry_after: str | None = None,
        details: Any = None,
    ):
        self.code = code
        self.exit_code = exit_code
        self.status = status
        self.retry_after = retry_after
        self.details = details
        super().__init__(message)

    def envelope(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error": {
                "code": self.code,
                "message": str(self),
                "status": self.status,
                "retry_after": self.retry_after,
                "details": self.details,
            },
            "exit_code": self.exit_code,
        }


def exit_code_for(code: str | None, status: int | None, *, unreachable: bool = False) -> int:
    """The exit code of a refusal or failure the market answered with (or none at all).

    `status` None without `unreachable` is an answer this tool cannot use (`answer_invalid`,
    `challenge_mismatch`, ...): asking again gets the same answer, so it is a refusal, not 7.
    """
    if unreachable or (status is not None and (status >= 500 or status == 429)):
        return EXIT_TRY_LATER
    if code in HUMAN_CODES:
        return EXIT_HUMAN_REQUIRED
    if status == 401:
        return EXIT_SIGN_IN
    if code in NOT_PERMITTED_CODES:
        return EXIT_NOT_PERMITTED
    return EXIT_INVALID


class Output:
    """Where a command's result and notes go, for a person or, with `--json`, a program."""

    def __init__(self, *, json_mode: bool):
        self.json_mode = json_mode

    def note(self, message: str) -> None:
        """A line for a person, on standard error: never part of the result."""
        print(message, file=sys.stderr)

    def line(self, message: str) -> None:
        """A line of the result for a person; nothing with `--json`."""
        if not self.json_mode:
            print(message)

    def success(self, data: Any, *, human: bool = True) -> None:
        """Print the result: the envelope with `--json`, else `data` for a person."""
        if self.json_mode:
            _print_json({"ok": True, "data": data})
        elif human:
            print_human(data)

    def failure(self, error: CommandError) -> int:
        if self.json_mode:
            _print_json(error.envelope())
        else:
            print(f"epicstaff-plugin: {error.code}: {error}", file=sys.stderr)
            if error.retry_after:
                unit = " seconds" if error.retry_after.isdigit() else ""
                print(f"try again after {error.retry_after}{unit}", file=sys.stderr)
            command = error.details.get("command") if isinstance(error.details, dict) else None
            if isinstance(command, str):
                print(f"a person runs: {command}", file=sys.stderr)
        return error.exit_code


def print_human(data: Any) -> None:
    """Print the market's JSON for a person: `key: value` lines, nested ones indented."""
    for line in human_lines(data):
        print(line)


def human_lines(data: Any, indent: str = "") -> list[str]:
    if isinstance(data, dict):
        lines: list[str] = []
        results = data.get("results")
        if isinstance(results, list) and all(isinstance(item, dict) for item in results):
            for key, value in data.items():
                if key != "results" and not isinstance(value, dict | list):
                    lines.append(f"{indent}{shown(key)}: {_scalar(value)}")
            if not results:
                lines.append(f"{indent}(none)")
            for item in results:
                lines.append("")
                lines.extend(human_lines(item, indent))
            return lines
        for key, value in data.items():
            lines.extend(_entry(shown(key), value, indent))
        return lines
    if isinstance(data, list):
        return [line for item in data for line in _entry("-", item, indent)]
    return [f"{indent}{_scalar(data)}"]


def _entry(label: str, value: Any, indent: str) -> list[str]:
    if isinstance(value, dict):
        if not value:
            return [f"{indent}{label}: {{}}"]
        return [f"{indent}{label}:", *human_lines(value, indent + "  ")]
    if isinstance(value, list):
        if all(not isinstance(item, dict | list) for item in value):
            return [f"{indent}{label}: {', '.join(_scalar(item) for item in value) or '-'}"]
        return [f"{indent}{label}:", *human_lines(value, indent + "  ")]
    return [f"{indent}{label}: {_scalar(value)}"]


def _scalar(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, str):
        return shown(value)
    return shown(str(value))


def shown(value: Any) -> str:
    """Text from the market as it may be printed: no control characters, a bounded length."""
    if not isinstance(value, str):
        return ""
    printable = "".join(
        character if not unicodedata.category(character).startswith("C") else " "
        for character in value
    ).strip()
    if len(printable) > MAX_SHOWN_TEXT_LENGTH:
        printable = printable[: MAX_SHOWN_TEXT_LENGTH - 1] + "\N{HORIZONTAL ELLIPSIS}"
    return printable


def shown_text(value: str) -> str:
    """A whole text file from the market as it may be printed: line breaks and tabs kept, every
    other control character replaced, no length bound."""
    return "".join(
        character
        if character in "\n\t" or not unicodedata.category(character).startswith("C")
        else "\N{REPLACEMENT CHARACTER}"
        for character in value
    )


def _print_json(document: dict[str, Any]) -> None:
    # ensure_ascii: a control or bidirectional character the market sent is escaped, never
    # printed as is.
    print(json.dumps(document, ensure_ascii=True, indent=2))
