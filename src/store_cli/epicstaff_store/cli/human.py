"""What a person reads: colour, status marks, aligned tables, key/value blocks, a package's
problems grouped by file, and the next command to run.

Colour is used only when the stream is a terminal, `NO_COLOR` is unset or empty and `TERM` is not
`dumb`; `FORCE_COLOR` (anything but `0`) turns it on without a terminal, `NO_COLOR` still wins.
The marks `✓ ✗ !` (and `… — ·`) become `+ x !` (and `... - -`) when the stream's encoding cannot
write them. A table is cut to the terminal's width; a pipe gets it whole.

Text from outside this tool, a package's problem or anything the market answered, goes through
`shown` before it is printed, so it cannot drive the terminal. None of this is used with `--json`.
"""

import codecs
import os
import re
import unicodedata
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, TextIO

from epicstaff_plugin.contracts.manifest import MANIFEST_FILE_NAME
from epicstaff_plugin.package_layout import CONTENTS_FILE_NAME, SIGNATURE_FILE_NAME
from epicstaff_plugin.problems import (
    CONTENTS_LOC,
    MANIFEST_LOC,
    PACKAGE_LOC,
    SIGNATURE_LOC,
    Problem,
)

MAX_SHOWN_TEXT_LENGTH = 500
MIN_COLUMN_WIDTH = 6
COLUMN_GAP = "  "
GREEN = "32"
RED = "31"
YELLOW = "33"
BOLD = "1"
DIM = "2"
SIZE_UNITS = ((1_000_000_000, "GB"), (1_000_000, "MB"), (1_000, "KB"))
SHORT_DIGEST_LENGTH = 12


@dataclass(frozen=True)
class Marks:
    ok: str
    failed: str
    attention: str
    ellipsis: str
    dash: str
    separator: str


UNICODE_MARKS = Marks(ok="✓", failed="✗", attention="!", ellipsis="…", dash="—", separator="·")
ASCII_MARKS = Marks(ok="+", failed="x", attention="!", ellipsis="...", dash="-", separator="-")


@dataclass(frozen=True)
class Style:
    """How one stream shows text: colour or not, which marks, and its width (0: no limit)."""

    color: bool
    marks: Marks
    width: int = 0

    def paint(self, text: str, code: str) -> str:
        return f"\x1b[{code}m{text}\x1b[0m" if self.color and text else text

    def ok(self, text: str) -> str:
        return f"{self.paint(self.marks.ok, GREEN)} {text}"

    def failed(self, text: str) -> str:
        return f"{self.paint(self.marks.failed, RED)} {text}"

    def attention(self, text: str, *, strong: bool = True) -> str:
        return f"{self.paint(self.marks.attention, YELLOW if strong else DIM)} {text}"

    def bold(self, text: str) -> str:
        return self.paint(text, BOLD)

    def dim(self, text: str) -> str:
        return self.paint(text, DIM)

    def cut(self, text: str, width: int) -> str:
        """`text` in at most `width` characters, its end replaced by the ellipsis when cut."""
        if len(text) <= width:
            return text
        ellipsis = self.marks.ellipsis
        if width <= len(ellipsis):
            return text[:width]
        return text[: width - len(ellipsis)] + ellipsis


def style_for(stream: TextIO, environment: Mapping[str, str] | None = None) -> Style:
    environment = os.environ if environment is None else environment
    return Style(
        color=_colour(stream, environment),
        marks=UNICODE_MARKS if _writes_unicode(stream) else ASCII_MARKS,
        width=_width(stream, environment),
    )


def _colour(stream: TextIO, environment: Mapping[str, str]) -> bool:
    if environment.get("NO_COLOR"):
        return False
    force = environment.get("FORCE_COLOR")
    if force and force != "0":
        return True
    if environment.get("TERM") == "dumb":
        return False
    return _is_terminal(stream)


def _is_terminal(stream: TextIO) -> bool:
    try:
        return bool(stream.isatty())
    except (AttributeError, ValueError):
        return False


def _writes_unicode(stream: TextIO) -> bool:
    encoding = getattr(stream, "encoding", None)
    if not encoding:
        return False
    try:
        codecs.lookup(encoding)
        marks = UNICODE_MARKS
        f"{marks.ok}{marks.failed}{marks.ellipsis}{marks.dash}{marks.separator}".encode(encoding)
    except (LookupError, UnicodeEncodeError):
        return False
    return True


def _width(stream: TextIO, environment: Mapping[str, str]) -> int:
    if not _is_terminal(stream):
        return 0
    try:
        return os.get_terminal_size(stream.fileno()).columns
    except (AttributeError, OSError, ValueError):
        columns = environment.get("COLUMNS", "")
        return int(columns) if columns.isdigit() else 0


# --- text from outside ------------------------------------------------------------------------------


def shown(value: Any) -> str:
    """Text from outside this tool as it may be printed: no control characters, a bounded length."""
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
    """A whole text file from outside as it may be printed: line breaks and tabs kept, every
    other control character replaced, no length bound."""
    return "".join(
        character
        if character in "\n\t" or not unicodedata.category(character).startswith("C")
        else "\N{REPLACEMENT CHARACTER}"
        for character in value
    )


def cell(value: Any) -> str:
    """A value from outside as one table cell or block value."""
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, list) and all(not isinstance(item, dict | list) for item in value):
        return ", ".join(cell(item) for item in value) or "-"
    if isinstance(value, dict | list):
        return f"({len(value)})"
    return shown(value if isinstance(value, str) else str(value))


# --- blocks -------------------------------------------------------------------------------------------


def table(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    style: Style,
    *,
    whole: Collection[int] = (),
    narrow: Collection[int] | None = None,
) -> list[str]:
    """Aligned columns, each as wide as its widest cell, cut to fit `style.width`. The columns at
    the indexes `narrow` (free text; every column but the `whole` ones when None) narrow first,
    the widest first, down to `MIN_COLUMN_WIDTH`; then the last columns that are not `whole` are
    left out. A `whole` column (an id a person copies) is never cut."""
    shown_columns = list(range(len(headers)))
    widths = {
        index: max([len(headers[index]), *(len(row[index]) for row in rows)])
        for index in shown_columns
    }
    if style.width:
        available = style.width - 1

        def total() -> int:
            return _total([widths[index] for index in shown_columns])

        while total() > available:
            narrowable = [
                index
                for index in shown_columns
                if index not in whole
                and (narrow is None or index in narrow)
                and widths[index] > MIN_COLUMN_WIDTH
            ]
            if not narrowable:
                break
            widest = max(narrowable, key=lambda index: widths[index])
            widths[widest] -= 1
        while total() > available:
            droppable = [index for index in shown_columns if index not in whole]
            if not droppable or len(shown_columns) == 1:
                break
            shown_columns.remove(droppable[-1])
    column_widths = [widths[index] for index in shown_columns]
    lines = [style.bold(_row([headers[index] for index in shown_columns], column_widths, style))]
    lines.extend(
        _row([row[index] for index in shown_columns], column_widths, style) for row in rows
    )
    return lines


def _total(widths: Sequence[int]) -> int:
    return sum(widths) + len(COLUMN_GAP) * (len(widths) - 1)


def _row(cells: Sequence[str], widths: Sequence[int], style: Style) -> str:
    return COLUMN_GAP.join(
        style.cut(text, width).ljust(width) for text, width in zip(cells, widths, strict=True)
    ).rstrip()


def key_values(pairs: Iterable[tuple[str, str]], style: Style, *, indent: str = "  ") -> list[str]:
    """`key   value` lines, the values aligned."""
    listed = list(pairs)
    if not listed:
        return []
    width = max(len(key) for key, _ in listed)
    return [f"{indent}{style.dim(key.ljust(width))}  {value}".rstrip() for key, value in listed]


def size_text(size: int) -> str:
    for scale, unit in SIZE_UNITS:
        if size >= scale:
            return f"{size / scale:.1f} {unit}"
    return f"{size} B"


def short_digest(digest: str, style: Style) -> str:
    if len(digest) <= SHORT_DIGEST_LENGTH * 2:
        return digest
    return digest[:SHORT_DIGEST_LENGTH] + style.marks.ellipsis + digest[-4:]


def plural(count: int, noun: str) -> str:
    return f"{count} {noun if count == 1 else noun + 's'}"


# --- problems ------------------------------------------------------------------------------------------

_PART_FILES = {
    MANIFEST_LOC: MANIFEST_FILE_NAME,
    CONTENTS_LOC: CONTENTS_FILE_NAME,
    SIGNATURE_LOC: SIGNATURE_FILE_NAME,
}
_PART = re.compile(r"^(?P<part>[A-Za-z_]+)(?P<rest>(?:[.\[].*)?)$")


def problem_place(loc: str) -> tuple[str, str]:
    """The file a problem's `loc` is in and where inside it, as a person looks for them.

    `<file>:<loc>` (a package of a market folder) splits at the first `:`; `package.<path>` is a
    file of the package; `manifest.*`, `contents.*` and `signature` are those files. Any other
    `loc` has no file: it is shown whole.
    """
    if ":" in loc:
        file, _, inside = loc.partition(":")
        return file, inside
    if loc.startswith(f"{PACKAGE_LOC}."):
        return loc[len(PACKAGE_LOC) + 1 :], ""
    match = _PART.match(loc)
    if match and match["part"] in _PART_FILES:
        return _PART_FILES[match["part"]], match["rest"].lstrip(".")
    return "", loc


def problem_lines(subject: str, problems: Sequence[Problem], style: Style) -> list[str]:
    """`✗ <subject> — N problems`, then the problems grouped by file in the order first found.

    A problem inside a file is `<where>: <message>`; one about the whole file is its message."""
    groups: dict[str, list[str]] = {}
    for problem in problems:
        file, inside = problem_place(shown(problem.loc))
        message = shown(problem.message)
        if not inside and file and file in message:
            # About the whole file, and naming it already (`<path>/manifest.json does not
            # exist`): one line, not the file's name twice.
            file = ""
        groups.setdefault(file, []).append(f"{inside}: {message}" if inside else message)
    lines = [
        style.failed(f"{shown(subject)} {style.marks.dash} {plural(len(problems), 'problem')}")
    ]
    for file, entries in groups.items():
        if file:
            lines.append(style.bold(file))
            lines.extend(f"  {entry}" for entry in entries)
        else:
            lines.extend(entries)
    return lines


def next_step(command: str, style: Style) -> str:
    """The one line that names the command to run next."""
    return f"{style.dim('Next:')} {command}"
