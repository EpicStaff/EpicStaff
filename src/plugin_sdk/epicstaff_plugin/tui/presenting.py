"""What a person reads of a command's result and events in the terminal UI, as plain lines.

Every value that came from a package, a file or a market passes through `shown`, which drops
control and bidirectional characters. These are `str`, which Textual would read as markup: the
widgets never get them as they are, only through `widgets.plain` (see the rule there), so a
market cannot style, hide or move what the UI shows, nor attach an action to it.
"""

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from epicstaff_plugin.cli.events import KINDS
from epicstaff_plugin.cli.human import shown
from epicstaff_plugin.cli.invoke import CommandResult
from epicstaff_plugin.cli.market_service.progress import size_text
from epicstaff_plugin.cli.output import EXIT_CODES
from epicstaff_plugin.tui.engine import lookup

MAX_DEPTH = 4
MAX_LIST_ITEMS = 50
MAX_TABLE_COLUMNS = 7
MAX_CELL_LENGTH = 60
_EXIT_MEANINGS = dict(EXIT_CODES)


def text(value: Any) -> str:
    """A scalar as one safe line."""
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return shown(str(value))


def data_lines(data: Any, *, depth: int = 0) -> list[str]:
    """A result as indented `name: value` lines; a long list is cut short."""
    indent = "  " * depth
    if depth >= MAX_DEPTH:
        return [f"{indent}..."]
    if isinstance(data, Mapping):
        lines = []
        for key, value in data.items():
            if isinstance(value, Mapping | list) and value:
                lines.append(f"{indent}{text(key)}:")
                lines.extend(data_lines(value, depth=depth + 1))
            else:
                lines.append(f"{indent}{text(key)}: {_scalar(value)}")
        return lines or [f"{indent}(empty)"]
    if isinstance(data, list):
        lines = []
        for item in data[:MAX_LIST_ITEMS]:
            if isinstance(item, Mapping | list):
                nested = data_lines(item, depth=depth + 1)
                lines.append(f"{indent}- {nested[0].strip()}")
                lines.extend(nested[1:])
            else:
                lines.append(f"{indent}- {_scalar(item)}")
        if len(data) > MAX_LIST_ITEMS:
            lines.append(f"{indent}... and {len(data) - MAX_LIST_ITEMS} more")
        return lines or [f"{indent}(none)"]
    return [f"{indent}{_scalar(data)}"]


def table(
    rows: Sequence[Mapping[str, Any]], columns: Sequence[str] = ()
) -> tuple[list[str], list[list[str]]]:
    """Headers and cells of a list of rows: the named columns (dotted paths), or the first
    plain fields the rows have."""
    if not columns:
        found: dict[str, None] = {}
        for row in rows:
            for key, value in row.items():
                if not isinstance(value, Mapping | list):
                    found.setdefault(key)
        columns = list(found)[:MAX_TABLE_COLUMNS]
    cells = [[_cell(lookup(row, column)) for column in columns] for row in rows]
    return [column.replace("_", " ").upper() for column in columns], cells


def failure_lines(result: CommandResult) -> list[str]:
    """Why a command failed: its code and message, the problems it found, and what to do."""
    error = result.error or {}
    lines = [f"{text(error.get('code'))}: {text(error.get('message'))}"]
    details = error.get("details")
    if isinstance(details, Mapping):
        for problem in details.get("problems") or []:
            if isinstance(problem, Mapping):
                location = text(problem.get("loc"))
                lines.append(f"  {location}: {text(problem.get('message'))}")
        for warning in details.get("warnings") or []:
            if isinstance(warning, Mapping):
                lines.append(f"  ! {text(warning.get('message'))}")
        if isinstance(details.get("command"), str):
            lines.append(f"a person runs: {text(details['command'])}")
    if error.get("retry_after"):
        lines.append(f"try again after {text(error['retry_after'])} seconds")
    meaning = _EXIT_MEANINGS.get(result.exit_code)
    if meaning:
        lines.append(f"exit {result.exit_code}: {meaning}")
    return lines


def warning_lines(data: Any) -> list[str]:
    """The warnings a successful command gave (`data.warnings`)."""
    warnings = data.get("warnings") if isinstance(data, Mapping) else None
    return [
        f"! {text(warning.get('message'))}"
        for warning in warnings or []
        if isinstance(warning, Mapping)
    ]


def pending_action_line(data: Any) -> str | None:
    """A request that became a pending action for its owner to approve."""
    pending = data.get("pending_action") if isinstance(data, Mapping) else None
    if not isinstance(pending, Mapping):
        return None
    return (
        f"pending action {text(pending.get('id'))}: {text(pending.get('summary'))}; "
        f"waiting for its owner's approval until {text(pending.get('expires_at'))}"
    )


def event_line(event: Mapping[str, Any]) -> str | None:
    """A progress event as a line for a person; None for one that shows nothing."""
    name = event.get("event")
    if name == "note":
        return text(event.get("message"))
    if name == "upload_started":
        return f"uploading {text(event.get('file'))} ({size_text(_number(event.get('size')))})"
    if name == "upload_progress":
        sent, total = _number(event.get("sent")), _number(event.get("total"))
        percent = int(sent * 100 / total) if total else 100
        return f"uploaded {size_text(sent)} of {size_text(total)} ({percent}%)"
    if name == "uploaded":
        return (
            f"uploaded: release {text(event.get('release_id'))}, state {text(event.get('state'))}"
        )
    if name == "pending_action_created":
        return f"pending action {text(event.get('id'))}: {text(event.get('summary'))}"
    if name == "phase_started" and event.get("phase") != "download_wheels":
        return f"{text(event.get('phase')).replace('_', ' ')}..."
    kind = KINDS.get(str(name))
    if kind is not None and kind.human is not None:
        line = kind.human(event)
        return text(line) if line is not None else None
    return None


def _scalar(value: Any) -> str:
    if isinstance(value, Mapping | list):
        return "(empty)"
    return text(value)


def _cell(value: Any) -> str:
    if isinstance(value, list):
        shown_value = ", ".join(
            text(item) for item in value if not isinstance(item, Mapping | list)
        )
    elif isinstance(value, Mapping):
        shown_value = "..."
    else:
        shown_value = text(value)
    return (
        shown_value
        if len(shown_value) <= MAX_CELL_LENGTH
        else shown_value[: MAX_CELL_LENGTH - 1] + "…"
    )


def _number(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def joined(lines: Iterable[str]) -> str:
    return "\n".join(lines)
