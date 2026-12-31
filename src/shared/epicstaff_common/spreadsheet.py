"""What the Excel and the Calc tools share: names of cells, how rows are shown, write checks.

Nothing here knows a file format, so it needs no library.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass

from epicstaff_common.office import (
    MAX_COLUMN,
    MAX_CONTENT_CHARACTERS,
    MAX_ROW,
    OfficeToolError,
    clean_text,
    is_cell_value,
    value_text,
)

_CELL = re.compile(r"\$?([A-Z]{1,3})\$?([1-9][0-9]{0,6})")
# SUM(B2:B3), a function with a cell name in it.
_FORMULA_WITHOUT_SIGN = re.compile(
    r"[A-Z][A-Z0-9.]*\(.{0,200}\b[A-Z]{1,3}\$?[1-9][0-9]*\b.*\)", re.IGNORECASE | re.DOTALL
)
# Whole columns come without rows, and whole rows without columns.
_RANGE_END = r"\$?([A-Z]{1,3})?\$?([1-9][0-9]{0,6})?"
_RANGE = re.compile(rf"{_RANGE_END}(?::{_RANGE_END})?")

_MAX_SHEET_NAMES_CHARACTERS = 5_000
_MAX_LISTED_CELLS = 20
_MAX_LISTED_CHARACTERS = 100


# ---- names of cells ----


def column_letters(column: int) -> str:
    letters = ""
    while column:
        column, rest = divmod(column - 1, 26)
        letters = chr(ord("A") + rest) + letters
    return letters


def _column_number(letters: str) -> int:
    number = 0
    for letter in letters:
        number = number * 26 + ord(letter) - ord("A") + 1
    return number


def parse_cell(name: str) -> tuple[int, int]:
    """Return (row, column) of a cell name such as `B2`."""
    match = _CELL.fullmatch(name.strip().upper())
    if match:
        row, column = int(match[2]), _column_number(match[1])
        if row <= MAX_ROW and column <= MAX_COLUMN:
            return row, column
    raise OfficeToolError(f"'{name}' is not a valid cell. Use a name like B2.")


@dataclass(frozen=True)
class CellArea:
    first_row: int = 1
    first_column: int = 1
    last_row: int = MAX_ROW
    last_column: int = MAX_COLUMN

    @property
    def name(self) -> str:
        return (
            f"{column_letters(self.first_column)}{self.first_row}:"
            f"{column_letters(self.last_column)}{self.last_row}"
        )

    def contains(self, row: int, column: int) -> bool:
        return (
            self.first_row <= row <= self.last_row
            and self.first_column <= column <= self.last_column
        )

    def overlaps(self, other: "CellArea") -> bool:
        return (
            self.first_row <= other.last_row
            and other.first_row <= self.last_row
            and self.first_column <= other.last_column
            and other.first_column <= self.last_column
        )


def parse_range(cell_range: str | None) -> CellArea:
    """Return the area of a range like `B2:D10`, `A:C` or `201:400`; no range is a whole sheet."""
    if not cell_range:
        return CellArea()
    match = _RANGE.fullmatch(cell_range.strip().upper())
    if match:
        first_column, first_row, last_column, last_row = match.groups()
        if ":" not in cell_range:
            last_column, last_row = first_column, first_row
        columns, rows = (first_column, last_column), (first_row, last_row)
        if any(columns + rows) and all(all(pair) or not any(pair) for pair in (columns, rows)):
            area = CellArea(
                int(first_row or 1),
                _column_number(first_column or "A"),
                int(last_row or MAX_ROW),
                _column_number(last_column) if last_column else MAX_COLUMN,
            )
            if (
                area.first_row <= area.last_row <= MAX_ROW
                and area.first_column <= area.last_column <= MAX_COLUMN
            ):
                return area
    raise OfficeToolError(
        f"'{cell_range}' is not a valid range. Use cells like B2:D10 or rows like 201:400."
    )


# ---- showing a sheet ----


@dataclass
class SheetRow:
    """The texts of a row from the first column of the shown area to its last filled cell."""

    number: int
    texts: list[str]

    @property
    def shortest_length(self) -> int:
        return sum(map(len, self.texts)) + len(self.texts)


def join_sheet_names(names: Iterable[str]) -> str:
    joined = ", ".join(names)
    if len(joined) > _MAX_SHEET_NAMES_CHARACTERS:
        joined = joined[:_MAX_SHEET_NAMES_CHARACTERS] + "..."
    return joined


def show_sheet(
    sheet_names: str,
    title: str,
    rows: list[SheetRow],
    cell_range: str | None,
    area: CellArea,
    max_rows: int,
    next_row: int | None = None,
) -> str:
    """Return the answer of a read tool: as many rows as fit, and how to read on.

    Args:
        rows: The rows that hold something. One more than fits tells where to read on from.
        cell_range: The area as the caller typed it.
        next_row: Where to read on from when the tool stopped before the end of the sheet.
    """
    heading = f"Sheets: {sheet_names}\nReading: {title}\n"
    if rows:
        return heading + _show_rows(
            rows, area, max_rows, MAX_CONTENT_CHARACTERS - len(heading), next_row
        )
    if next_row:
        return f"{heading}No values before row {next_row}. {_read_on(area, next_row)}"
    place = f"{cell_range} of sheet '{title}'" if cell_range else f"Sheet '{title}'"
    return f"{heading}{place} is empty."


def _header(first_column: int, width: int) -> str:
    return "".join(
        f"\t{column_letters(column)}" for column in range(first_column, first_column + width)
    )


def _cut_row(row: SheetRow, first_column: int, free_characters: int) -> tuple[list[str], str]:
    """Return a header and a line with the first cells of a row too long to show, and a notice."""
    letters = [
        column_letters(column) for column in range(first_column, first_column + len(row.texts))
    ]
    free_characters -= len(str(row.number))
    shown = []
    for letter, text in zip(letters, row.texts, strict=True):
        needed = len(letter) + len(text) + 2
        if needed > free_characters:
            break
        shown.append(text)
        free_characters -= needed
    if shown:
        notice = f"Row {row.number} is too long to show whole."
    else:
        shown = [row.texts[0][: free_characters - len(letters[0]) - 2]]
        notice = f"The text of cell {letters[0]}{row.number} was cut."
    if len(shown) < len(letters):
        rest = f"{letters[len(shown)]}{row.number}:{letters[-1]}{row.number}"
        notice += f' Read its other cells with cell_range="{rest}".'
    lines = [_header(first_column, len(shown)), "\t".join([str(row.number), *shown])]
    return lines, notice


def _show_rows(
    rows: list[SheetRow],
    area: CellArea,
    max_rows: int,
    free_characters: int,
    next_row: int | None,
) -> str:
    """Return the table of rows that fits, and how to read on when some don't."""
    lines = []
    width = 0
    header = ""
    used = 0
    for row in rows[:max_rows]:
        line = "\t".join([str(row.number), *row.texts])
        if len(row.texts) > width:
            wider_header = _header(area.first_column, len(row.texts))
        else:
            wider_header = header
        if used + len(line) + 1 + len(wider_header) > free_characters:
            break
        lines.append(line)
        used += len(line) + 1
        width = max(width, len(row.texts))
        header = wider_header

    notices = []
    if lines:
        lines.insert(0, header)
        shown = len(lines) - 1
    else:
        lines, notice = _cut_row(rows[0], area.first_column, free_characters)
        notices.append(notice)
        shown = 1
    if shown < len(rows):
        next_row = rows[shown].number
    if next_row:
        notices.append(_read_on(area, next_row))
    if notices:
        lines.append("\n" + " ".join(notices))
    return "\n".join(lines)


def _read_on(area: CellArea, next_row: int) -> str:
    first = last = ""
    if (area.first_column, area.last_column) != (1, MAX_COLUMN):
        first, last = map(column_letters, (area.first_column, area.last_column))
    return f'More rows follow. Read on with cell_range="{first}{next_row}:{last}{area.last_row}".'


# ---- writing rows ----


def check_rows(rows: list) -> None:
    if not isinstance(rows, list) or not all(
        isinstance(row, list) and all(map(is_cell_value, row)) for row in rows
    ):
        raise OfficeToolError(
            'rows must be a list of rows like [["Item", "Price"], ["Desk", "100"]], with one '
            "text, finite number, boolean or null per cell."
        )
    if not any(rows):
        raise OfficeToolError("rows is empty, so there is nothing to write.")


def check_formulas(rows: list[list], allow_formulas: bool | None) -> str:
    """Refuse text that starts with `=` when the call doesn't say what to do with it.

    A model that repeats a refused call may drop the `=` of its formulas. So with
    `allow_formulas` and no `=` at all, a function like `SUM(B2:B3)` is refused too.

    Returns:
        The notice for the answer when such text is kept as text, else an empty text.
    """
    # Cleaned first: a control character before the = would hide it here, but not in the file.
    texts = [clean_text(value) for row in rows for value in row if isinstance(value, str)]
    formulas = [text for text in texts if text.startswith("=") and len(text) > 1]
    if allow_formulas and not formulas:
        stripped = map(str.strip, texts)
        without_sign = [text for text in stripped if _FORMULA_WITHOUT_SIGN.fullmatch(text)]
        if without_sign:
            first = value_text(without_sign[0])
            raise OfficeToolError(
                f"Nothing was written: {len(without_sign)} cell(s) look like a formula without =. "
                f"Send ={first} instead of {first}, with allow_formulas=true, and do the same for "
                "every other formula. Only for a cell that is no formula: put ' before it."
            )
    if not formulas or allow_formulas:
        return ""
    if allow_formulas is None:
        raise OfficeToolError(
            f"Nothing was written: {len(formulas)} cell(s) start with =, the first is "
            f"{value_text(formulas[0])[:_MAX_LISTED_CHARACTERS]}. Send exactly the same rows "
            "again, with the =. Add allow_formulas=true if they are formulas you wrote yourself, or "
            "allow_formulas=false if they are plain text."
        )
    return (
        f"\n{len(formulas)} cell(s) that start with = were kept as text, because allow_formulas is "
        "false."
    )


def check_target_sheet(
    file_path: str, sheet: str | None, sheet_names: list[str], *, add_sheet: bool
) -> None:
    """Refuse a write to an existing file that names no sheet to add, or an unknown one."""
    if add_sheet and not sheet:
        raise OfficeToolError(
            "Nothing was written: add_sheet=true needs the name of the new sheet in sheet."
        )
    if not sheet or add_sheet or sheet.lower() in map(str.lower, sheet_names):
        return
    raise OfficeToolError(
        f"Nothing was written: '{file_path}' has no sheet named '{sheet}'. Its sheets: "
        f"{join_sheet_names(map(repr, sheet_names))}. Pass one of these names, or add_sheet=true "
        "to add a new sheet."
    )


def written_area(rows: list[list], first_row: int, first_column: int, program: str) -> CellArea:
    """Return the area the rows fill, refusing rows that run over the edge of the sheet."""
    last_row = first_row + len(rows) - 1
    last_column = first_column + max(map(len, rows)) - 1
    if last_row > MAX_ROW or last_column > MAX_COLUMN:
        raise OfficeToolError(
            f"The rows don't fit on the sheet: they would end in row {last_row}, column "
            f"{last_column}, and {program} has {MAX_ROW} rows and {MAX_COLUMN} columns."
        )
    return CellArea(first_row, first_column, last_row, last_column)


class ReplacedCells:
    """Counts the filled cells a write gives other content, and lists the first of them."""

    def __init__(self) -> None:
        self.count = 0
        self._listed: list[str] = []

    def add(self, cell_name: str, old_text: str) -> None:
        self.count += 1
        if self.count <= _MAX_LISTED_CELLS:
            self._listed.append(f"{cell_name} ({old_text[:_MAX_LISTED_CHARACTERS]})")

    def refuse(self) -> None:
        """Refuse the write when it replaces something, for a call without `overwrite`."""
        if not self.count:
            return
        more = (
            f" and {self.count - len(self._listed)} more" if self.count > len(self._listed) else ""
        )
        raise OfficeToolError(
            f"Nothing was written: {self.count} filled cell(s) would be replaced: "
            f"{', '.join(self._listed)}{more}. To replace them, pass overwrite=true. To add rows "
            "after the last filled row, leave out start_cell. To add a row above a total, write "
            "the new row and the total row again with overwrite=true. A total formula also needs "
            "allow_formulas=true, and ranges that cover the new row."
        )


def write_answer(
    file_path: str,
    title: str,
    area: CellArea,
    rows: list[list],
    replaced: ReplacedCells,
    formula_notice: str,
    *,
    is_new_sheet: bool,
) -> str:
    """Return the answer of a write tool: what it wrote and replaced."""
    kind = "new sheet" if is_new_sheet else "sheet"
    first_cell = f"{column_letters(area.first_column)}{area.first_row}"
    answer = (
        f"Wrote {len(rows)} row(s) to {kind} '{title}' of '{file_path}', starting at "
        f"cell {first_cell}."
    )
    if replaced.count:
        answer += f" {replaced.count} filled cell(s) were replaced."
    return answer + formula_notice
