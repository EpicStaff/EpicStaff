import io
from collections.abc import Iterator
from dataclasses import dataclass

import openpyxl
from epicstaff_common.office import (
    MAX_COLUMN,
    MAX_CONTENT_CHARACTERS,
    MAX_ROW,
    OfficeStorage,
    OfficeToolError,
    check_extension,
    formula_text,
    office_tool,
    opening,
    select_sheet,
    value_text,
)
from openpyxl.utils import get_column_letter, range_boundaries

_MAX_SHEET_NAMES_CHARACTERS = 5_000
# Empty cells too: a row with one cell in the last column passes 16,384 of them.
_MAX_PASSED_CELLS = 10_000_000


@dataclass
class _Range:
    first_column: int = 1
    first_row: int = 1
    last_column: int = MAX_COLUMN
    last_row: int = MAX_ROW


@dataclass
class _Row:
    number: int
    texts: list[str]
    # Formula by position in `texts`; its text stays empty until the stored value is read.
    formulas: dict[int, str]

    @property
    def shortest_length(self) -> int:
        return sum(map(len, self.texts)) + sum(map(len, self.formulas.values())) + len(self.texts)


def _parse_range(cell_range: str | None) -> _Range:
    if not cell_range:
        return _Range()
    try:
        given = range_boundaries(cell_range.upper())
    except (ValueError, TypeError):
        bounds = None
    else:
        # Whole rows (201:400) come without columns, whole columns (A:C) without rows.
        whole_sheet = (1, 1, MAX_COLUMN, MAX_ROW)
        bounds = _Range(
            *(
                default if bound is None else bound
                for bound, default in zip(given, whole_sheet, strict=True)
            )
        )
    if (
        bounds is None
        or not 1 <= bounds.first_column <= bounds.last_column <= MAX_COLUMN
        or not 1 <= bounds.first_row <= bounds.last_row <= MAX_ROW
    ):
        raise OfficeToolError(
            f"'{cell_range}' is not a valid range. Use cells like B2:D10 or rows like 201:400."
        )
    return bounds


def _open(content: bytes, path: str, *, stored_values: bool):
    """Open the workbook for streaming, with formulas or with the values stored for them."""
    with opening(path):
        return openpyxl.load_workbook(
            io.BytesIO(content), read_only=True, data_only=stored_values, keep_links=False
        )


def _cells_by_row(sheet, path: str, bounds: _Range) -> Iterator[tuple[int, tuple]]:
    # The size a file declares can be wrong or huge, so the end of the data is what counts.
    sheet.reset_dimensions()
    last_column = None if bounds.last_column == MAX_COLUMN else bounds.last_column
    with opening(path):
        rows = sheet.iter_rows(
            min_row=bounds.first_row,
            max_row=bounds.last_row,
            min_col=bounds.first_column,
            max_col=last_column,
        )
        yield from enumerate(rows, start=bounds.first_row)


def _collect_rows(sheet, path: str, bounds: _Range, max_rows: int) -> tuple[list[_Row], int | None]:
    """Read the rows that hold something, up to one more than fits in the answer.

    The extra row tells where to read on from.

    Returns:
        The rows, and the row number to read on from when the sheet has too many cells for one call.
    """
    rows = []
    characters = 0
    passed_cells = 0
    for number, cells in _cells_by_row(sheet, path, bounds):
        if passed_cells > _MAX_PASSED_CELLS:
            return rows, number
        passed_cells += len(cells)
        texts = []
        formulas = {}
        for index, cell in enumerate(cells):
            if cell.data_type == "f":
                formulas[index] = value_text(formula_text(cell.value))
                texts.append("")
            else:
                texts.append(value_text(cell.value))
        while texts and not texts[-1] and len(texts) - 1 not in formulas:
            texts.pop()
        if not texts:
            continue
        rows.append(_Row(number, texts, formulas))
        if len(rows) > max_rows or characters > MAX_CONTENT_CHARACTERS:
            break
        characters += rows[-1].shortest_length
    return rows, None


def _add_formula_results(sheet, path: str, bounds: _Range, rows: list[_Row]) -> None:
    """Fill in the formula cells as `value (=formula)`."""
    rows_with_formulas = {row.number: row for row in rows if row.formulas}
    read = _Range(
        bounds.first_column, min(rows_with_formulas), bounds.last_column, max(rows_with_formulas)
    )
    for number, cells in _cells_by_row(sheet, path, read):
        if number not in rows_with_formulas:
            continue
        row = rows_with_formulas[number]
        for index, formula in row.formulas.items():
            cell = cells[index]
            # Excel stores an empty text result as a text cell without a value.
            if cell.value is None and cell.data_type != "str":
                row.texts[index] = f"{formula} (not calculated)"
            else:
                row.texts[index] = f"{value_text(cell.value)} ({formula})".lstrip()


def _header(first_column: int, width: int) -> str:
    return "".join(
        f"\t{get_column_letter(column)}" for column in range(first_column, first_column + width)
    )


def _cut_row(row: _Row, first_column: int, free_characters: int) -> tuple[list[str], str]:
    """Return a header and a line with the first cells of a row too long to show, and a notice."""
    letters = [
        get_column_letter(column) for column in range(first_column, first_column + len(row.texts))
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


def _show(
    rows: list[_Row], bounds: _Range, max_rows: int, free_characters: int, next_row: int | None
) -> str:
    """Return the table of rows that fits, and how to read on when some don't."""
    lines = []
    width = 0
    header = ""
    used = 0
    for row in rows[:max_rows]:
        line = "\t".join([str(row.number), *row.texts])
        if len(row.texts) > width:
            wider_header = _header(bounds.first_column, len(row.texts))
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
        lines, notice = _cut_row(rows[0], bounds.first_column, free_characters)
        notices.append(notice)
        shown = 1
    if shown < len(rows):
        next_row = rows[shown].number
    if next_row:
        notices.append(_read_on(bounds, next_row))
    if notices:
        lines.append("\n" + " ".join(notices))
    return "\n".join(lines)


def _read_on(bounds: _Range, next_row: int) -> str:
    first = last = ""
    if (bounds.first_column, bounds.last_column) != (1, MAX_COLUMN):
        first, last = map(get_column_letter, (bounds.first_column, bounds.last_column))
    return f'More rows follow. Read on with cell_range="{first}{next_row}:{last}{bounds.last_row}".'


@office_tool
def main(
    file_path: str,
    sheet: str | None = None,
    cell_range: str | None = None,
    max_rows: int = 200,
) -> str:
    check_extension(file_path, ".xlsx", also=(".xlsm",))
    if max_rows < 1:
        raise OfficeToolError(f"max_rows must be >= 1, got {max_rows}.")
    bounds = _parse_range(cell_range)

    content = OfficeStorage().read(file_path, limits_xml=False)
    workbook = _open(content, file_path, stored_values=False)
    sheet_names = ", ".join(workbook.sheetnames)
    if len(sheet_names) > _MAX_SHEET_NAMES_CHARACTERS:
        sheet_names = sheet_names[:_MAX_SHEET_NAMES_CHARACTERS] + "..."
    selected = select_sheet(workbook, sheet)
    if selected is None:
        raise OfficeToolError(
            f"'{file_path}' has no sheet named '{sheet}'. Its sheets: {sheet_names}"
        )
    title = selected.title

    rows, next_row = _collect_rows(selected, file_path, bounds, max_rows)
    if any(row.formulas for row in rows):
        # One workbook at a time: each holds every text of the file in memory.
        del workbook, selected
        values_workbook = _open(content, file_path, stored_values=True)
        _add_formula_results(values_workbook[title], file_path, bounds, rows)

    heading = f"Sheets: {sheet_names}\nReading: {title}\n"
    if not rows and next_row:
        return f"{heading}No values before row {next_row}. {_read_on(bounds, next_row)}"
    if not rows:
        place = f"{cell_range} of sheet '{title}'" if cell_range else f"Sheet '{title}'"
        return f"{heading}{place} is empty."
    return heading + _show(rows, bounds, max_rows, MAX_CONTENT_CHARACTERS - len(heading), next_row)
