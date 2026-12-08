"""How a market service command shows the market's answer, and the exit code it ends with.

With `--json` a command prints the envelope every command prints (`epicstaff_plugin.cli.output`),
its `data` the market's JSON, unchanged, and a refusal's `status`, `retry_after` and `details`
taken from the market's answer.

Without it, the data is printed for a person on standard output and notes go to standard error:
a list of objects as a table with a `3 builds · page 1 of 2` footer, anything else as `key: value`
lines. Text the market answered with is printed without its control characters (`human.shown`),
so an answer cannot drive the terminal.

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

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from epicstaff_plugin.cli.human import Style, cell, shown, shown_text, table
from epicstaff_plugin.cli.market_service.columns import Column
from epicstaff_plugin.cli.output import (
    EXIT_HUMAN_REQUIRED,
    EXIT_INVALID,
    EXIT_NOT_PERMITTED,
    EXIT_OUTCOME_UNKNOWN,
    EXIT_SIGN_IN,
    EXIT_TRY_LATER,
    EXIT_USAGE,
    ErrorCode,
)

__all__ = ["shown", "shown_text"]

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

MARKET_NOT_HTTPS = ErrorCode(
    "market_not_https",
    EXIT_USAGE,
    "the https:// market address answers plain http: give http:// for localhost, else the "
    "right address",
)
"""A wrong address, not an unreachable market: asking again gets the same answer."""

MARKET_SERVICE_ERROR_CODES: tuple[ErrorCode, ...] = (
    ErrorCode("not_signed_in", EXIT_SIGN_IN, "nothing is kept for the market: market login"),
    ErrorCode("unreachable", EXIT_TRY_LATER, "the market could not be reached"),
    MARKET_NOT_HTTPS,
    ErrorCode("try_later", EXIT_TRY_LATER, "the market could not finish: run it again later"),
    ErrorCode("redirect", EXIT_INVALID, "the market redirected; give its own address"),
    ErrorCode("answer_invalid", EXIT_INVALID, "an answer from the market this tool cannot use"),
    ErrorCode("answer_not_json", EXIT_INVALID, "the market's answer is not JSON"),
    ErrorCode("answer_too_large", EXIT_INVALID, "the market's answer is too large"),
    ErrorCode("download_too_large", EXIT_INVALID, "a download is larger than this tool accepts"),
    ErrorCode("cannot_write", EXIT_USAGE, "a download cannot be written where --out says"),
    ErrorCode("challenge_mismatch", EXIT_INVALID, "the key-proof challenge names another market"),
    ErrorCode(
        "plugin_id_mismatch",
        EXIT_INVALID,
        "plugins remove: the id typed is not the plugin's; nothing was sent",
    ),
    ErrorCode(
        "versions_unsupported",
        EXIT_INVALID,
        "the market keeps no versions: it is older than this tool; builds submit still works",
    ),
    ErrorCode(
        HUMAN_CONFIRMATION_REQUIRED,
        EXIT_HUMAN_REQUIRED,
        "a person must run details.command at a terminal",
    ),
    ErrorCode("outcome_unknown", EXIT_OUTCOME_UNKNOWN, "--wait ended before a decision"),
    ErrorCode("build_failed", EXIT_INVALID, "--wait: the build failed its checks"),
    ErrorCode("build_rejected", EXIT_INVALID, "--wait: the build was rejected"),
    *(
        ErrorCode(f"pending_action_{status}", EXIT_INVALID, f"--wait: the pending action {meaning}")
        for status, meaning in (
            ("rejected", "was rejected"),
            ("failed", "failed when it ran"),
            ("cancelled", "was cancelled"),
            ("expired", "expired"),
            ("approved", "was approved, but its run answered other than 2xx"),
        )
    ),
    *(
        ErrorCode(code, EXIT_HUMAN_REQUIRED, "the market asks for a person")
        for code in sorted(HUMAN_CODES)
    ),
    *(
        ErrorCode(code, EXIT_NOT_PERMITTED, "the credential may not do this")
        for code in sorted(NOT_PERMITTED_CODES)
    ),
)
"""The codes a market service command sets itself, and the market's codes whose exit code is
fixed. Any other code of the market is passed on as it is: 4 after a 401, 7 after a 5xx or 429,
else 1."""


@dataclass(frozen=True)
class Listing:
    """What a person reads under a list: what it lists, which page of it, and its columns."""

    noun: str | None = None
    page: int | None = None
    every_page: bool = False
    columns: tuple[Column, ...] | None = None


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


def print_human(data: Any, listing: Listing | None = None, style: Style | None = None) -> None:
    """Print the market's JSON for a person: a list of objects as a table (with `style`), anything
    else as `key: value` lines, nested ones indented."""
    if style is not None:
        rows = _rows(data)
        if rows is not None:
            for line in listing_lines(data, rows, listing or Listing(), style):
                print(line)
            return
    for line in human_lines(data):
        print(line)


def _rows(data: Any) -> list[dict[str, Any]] | None:
    results = data.get("results") if isinstance(data, dict) else data
    if isinstance(results, list) and all(isinstance(item, dict) for item in results):
        return results
    return None


def listing_lines(
    data: Any, rows: list[dict[str, Any]], listing: Listing, style: Style
) -> list[str]:
    """A table of the list command's columns (or, without, of the rows' plain fields) and a
    footer."""
    lines = []
    if rows:
        if listing.columns:
            now = datetime.now().astimezone()
            columns = listing.columns
            lines.extend(
                table(
                    [column.header for column in columns],
                    [[column.text(row, style, now) for column in columns] for row in rows],
                    style,
                    whole=[index for index, column in enumerate(columns) if column.whole],
                    narrow=[index for index, column in enumerate(columns) if column.free],
                )
            )
        else:
            lines.extend(_plain_table(rows, style))
    lines.append(style.dim(_footer(data, rows, listing, style)))
    return lines


def _plain_table(rows: list[dict[str, Any]], style: Style) -> list[str]:
    """The fallback: every field that is a plain value or a list of them, in the order found."""
    fields: list[str] = []
    for row in rows:
        for key, value in row.items():
            plain = not isinstance(value, dict | list) or all(
                not isinstance(item, dict | list) for item in value
            )
            if key not in fields and plain:
                fields.append(key)
    if not fields:
        return []
    return table(
        [shown(name) for name in fields],
        [[cell(row.get(name)) for name in fields] for row in rows],
        style,
    )


def _footer(data: Any, rows: list[dict[str, Any]], listing: Listing, style: Style) -> str:
    total = data.get("count", data.get("total")) if isinstance(data, dict) else None
    if not isinstance(total, int) or isinstance(total, bool):
        total = len(rows)
    noun = listing.noun or "items"
    text = f"{total} {_singular(noun) if total == 1 else noun}"
    if listing.every_page or not isinstance(data, dict) or "results" not in data:
        return text
    page = listing.page or 1
    if page == 1:
        pages = math.ceil(total / len(rows)) if rows and total > len(rows) else 1
        return f"{text} {style.marks.separator} page 1 of {pages}"
    return f"{text} {style.marks.separator} page {page}"


def _singular(noun: str) -> str:
    words = noun.split(" ")
    last = words[-1]
    if last.endswith("ies"):
        last = last[:-3] + "y"
    elif last.endswith("s"):
        last = last[:-1]
    return " ".join([*words[:-1], last])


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
