import io
import re
from collections import defaultdict
from datetime import date, datetime, time
from typing import NamedTuple

import openpyxl
from epicstaff_common.office import (
    MAX_COLUMN,
    MAX_ROW,
    EditableWorkbook,
    OfficeStorage,
    OfficeToolError,
    as_text,
    check_extension,
    clean_text,
    filled_cells,
    formula_notice,
    formula_text,
    is_cell_value,
    office_tool,
    opening,
    select_sheet,
    set_cell,
    value_text,
)
from openpyxl.cell import Cell, MergedCell
from openpyxl.styles import Font
from openpyxl.utils import column_index_from_string, get_column_letter
from openpyxl.worksheet.cell_range import CellRange
from openpyxl.worksheet.formula import ArrayFormula, DataTableFormula

_CELL = re.compile(r"\$?([A-Z]{1,3})\$?([1-9][0-9]{0,6})")
_MAX_SHEET_NAME_CHARACTERS = 31
# The parts of a formula that are not code: a "text", a 'sheet name' and the [column] of a table,
# where ' goes before a special character.
_QUOTED_PART = re.compile(
    r""""(?:[^"]|"")*"|'(?:[^']|'')*'|\[(?:'.|[^'\[\]]|\[(?:'.|[^'\[\]])*\])*\]""", re.DOTALL
)
_OUTSIDE_FUNCTION = re.compile(
    r"(?<!\w)(?:WEBSERVICE|HYPERLINK|IMAGE|RTD|DDE|CALL|REGISTER(?:\.ID)?)\s*\(", re.IGNORECASE
)
# [book]Sheet!A1, in a formula whose quoted parts are empty.
_OTHER_BOOK = re.compile(r"\[\](?:''|[^\s!(){},;+*/^&=<>%-])*!")
_MAX_SHEET_NAMES_CHARACTERS = 5_000
_MAX_LISTED_CELLS = 20
_MAX_LISTED_CHARACTERS = 100
_MIN_WIDTH = 9
_MAX_WIDTH = 60


def _check_rows(rows: list) -> None:
    if not isinstance(rows, list) or not all(
        isinstance(row, list) and all(map(is_cell_value, row)) for row in rows
    ):
        raise OfficeToolError(
            'rows must be a list of rows like [["Item", "Price"], ["Desk", "100"]], with one '
            "text, finite number, boolean or null per cell."
        )
    if not any(rows):
        raise OfficeToolError("rows is empty, so there is nothing to write.")


def _check_formulas(rows: list[list], allow_formulas: bool | None) -> str:
    """Refuse text that starts with `=` when the call doesn't say what to do with it.

    Returns:
        The notice for the answer when such text is kept as text, else an empty text.
    """
    # Cleaned first: a control character before the = would hide it here, but not in the file.
    texts = [clean_text(value) for row in rows for value in row if isinstance(value, str)]
    formulas = [text for text in texts if text.startswith("=") and len(text) > 1]
    if not formulas or allow_formulas:
        return ""
    if allow_formulas is None:
        raise OfficeToolError(
            f"Nothing was written: {len(formulas)} cell(s) start with =, the first is "
            f"{value_text(formulas[0])[:_MAX_LISTED_CHARACTERS]}. Send the same rows again, "
            "unchanged, with allow_formulas=false to keep them as text, or with allow_formulas=true "
            "to write formulas, only if you wrote them yourself."
        )
    return (
        f"\n{len(formulas)} cell(s) that start with = were kept as text, because allow_formulas is "
        "false."
    )


def _check_target_sheet(
    file_path: str, sheet: str | None, sheet_names: list[str], *, add_sheet: bool
) -> None:
    """Refuse a write to an existing file that names no sheet to add, or an unknown one."""
    if add_sheet and not sheet:
        raise OfficeToolError(
            "Nothing was written: add_sheet=true needs the name of the new sheet in sheet."
        )
    if not sheet or add_sheet or sheet.lower() in map(str.lower, sheet_names):
        return
    names = ", ".join(sheet_names)
    if len(names) > _MAX_SHEET_NAMES_CHARACTERS:
        names = names[:_MAX_SHEET_NAMES_CHARACTERS] + "..."
    raise OfficeToolError(
        f"Nothing was written: '{file_path}' has no sheet named '{sheet}'. Its sheets: "
        f"{names}. Pass one of these names, or add_sheet=true to add a new sheet."
    )


def _check_sheet_name(name: str) -> None:
    if (
        not name.strip()
        or len(name) > _MAX_SHEET_NAME_CHARACTERS
        or re.search(r"[\\/*?:\[\]\n\t]", name)
        or name.startswith("'")
        or name.endswith("'")
        or name != clean_text(name)
        or name.lower() == "history"
    ):
        raise OfficeToolError(
            f"'{name}' is not a valid sheet name. Excel allows 1 to 31 characters, without "
            "\\ / * ? : [ ], without ' at the start or end, and not the name History."
        )


def _parse_cell(start_cell: str) -> tuple[int, int]:
    """Return (row, column) of a cell name such as `B2`."""
    match = _CELL.fullmatch(start_cell.strip().upper())
    if match:
        row, column = int(match[2]), column_index_from_string(match[1])
        if row <= MAX_ROW and column <= MAX_COLUMN:
            return row, column
    raise OfficeToolError(f"'{start_cell}' is not a valid cell. Use a name like B2.")


def _reaches_outside(formula: str) -> bool:
    """Tell if a formula can send data out, start a program or read another file.

    A formula whose quotes or brackets don't match counts too: Excel may read it in another way.
    """
    parts = _QUOTED_PART.findall(formula)
    without_texts = _QUOTED_PART.sub(
        lambda part: '""' if part[0].startswith('"') else part[0], formula
    )
    code = _QUOTED_PART.sub(lambda part: part[0][0] + part[0][-1], formula)
    return (
        _OUTSIDE_FUNCTION.search(without_texts) is not None
        or "\\" in without_texts
        or "|" in code
        or _OTHER_BOOK.search(code) is not None
        # The name of a sheet can't hold these, the path of a file does.
        or any(part.startswith("'") and re.search(r"[/\[]", part) for part in parts)
        or re.search(r"[\"'\[\]]", _QUOTED_PART.sub("", formula)) is not None
    )


class _FormulaRange(NamedTuple):
    """The cells that one array formula or data table fills."""

    first_cell: Cell
    formula: ArrayFormula | DataTableFormula
    area: CellRange

    def is_replaced(self) -> bool:
        return self.first_cell.value is not self.formula


def _formula_ranges(sheet) -> list[_FormulaRange]:
    return [
        _FormulaRange(cell, cell.value, CellRange(cell.value.ref))
        for cell in filled_cells(sheet)
        # A formula that fills only its own cell needs no check, and a sheet can have thousands.
        if isinstance(cell.value, ArrayFormula | DataTableFormula) and ":" in cell.value.ref
    ]


def _content(cell) -> tuple[object, str]:
    """Return the value and its type, which tells 1 from TRUE and a formula from its text."""
    value = cell.value
    if value in (None, ""):
        return None, "n"
    if isinstance(value, float):
        # Excel shows 15 digits, so 0.30000000000000004 is written back as 0.3.
        value = float(f"{value:.15g}")
    # openpyxl reads every date back as a datetime.
    if isinstance(value, date) and not isinstance(value, datetime):
        value = datetime.combine(value, time.min)
    return value, cell.data_type


def _table_headers(sheet) -> set[tuple[int, int]]:
    """Return (row, column) of every cell that is the header of a table column."""
    areas = [CellRange(table.ref) for table in sheet.tables.values() if table.headerRowCount != 0]
    return {
        (area.min_row, column) for area in areas for column in range(area.min_col, area.max_col + 1)
    }


def _write_rows(
    sheet,
    rows: list[list],
    first_row: int,
    first_column: int,
    formula_ranges: list[_FormulaRange],
    *,
    allow_formulas: bool,
) -> tuple[int, list[str]]:
    """Write the rows.

    Returns:
        How many filled cells got other content, and the first of them as `A3 (Total)`.
    """
    last_row = first_row + len(rows) - 1
    last_column = first_column + max(map(len, rows)) - 1
    if last_row > MAX_ROW or last_column > MAX_COLUMN:
        raise OfficeToolError(
            f"The rows don't fit on the sheet: they would end in row {last_row}, column "
            f"{last_column}, and Excel has {MAX_ROW} rows and {MAX_COLUMN} columns."
        )
    headers = _table_headers(sheet)
    ranges_by_row = defaultdict(list)
    for formula_range in formula_ranges:
        area = formula_range.area
        if area.min_col <= last_column and area.max_col >= first_column:
            for row_number in range(max(area.min_row, first_row), min(area.max_row, last_row) + 1):
                ranges_by_row[row_number].append(formula_range)
    replaced = 0
    listed = []
    for row_number, values in enumerate(rows, start=first_row):
        for column, value in enumerate(values, start=first_column):
            cell = sheet.cell(row_number, column)
            if isinstance(cell, MergedCell):
                if value in (None, ""):
                    continue
                raise OfficeToolError(
                    f"Cell {cell.coordinate} of sheet '{sheet.title}' is inside merged cells, "
                    "where only the top left cell can hold a value. Nothing was written."
                )
            if (row_number, column) in headers:
                # Excel takes only text as a table header, so 2026 must not become a number.
                value = "'" + as_text(value).removeprefix("'")
            before = _content(cell)
            set_cell(cell, value, allow_formula=allow_formulas)
            if cell.data_type == "f" and _reaches_outside(cell.value):
                raise OfficeToolError(
                    f"Nothing was written: the formula for cell {cell.coordinate} reaches "
                    "outside the workbook (a web address, another file or another program), or its "
                    "quotes or brackets don't match."
                )
            if before == _content(cell):
                continue
            for formula_range in ranges_by_row.get(row_number, ()):
                _check_formula_range(formula_range, cell)
            old_value, old_type = before
            if old_value is None:
                continue
            replaced += 1
            if replaced <= _MAX_LISTED_CELLS:
                text = value_text(formula_text(old_value) if old_type == "f" else old_value)
                listed.append(f"{cell.coordinate} ({text[:_MAX_LISTED_CHARACTERS]})")
    _grow_tables(
        sheet,
        CellRange(min_row=first_row, max_row=last_row, min_col=first_column, max_col=last_column),
    )
    return replaced, listed


def _check_formula_range(formula_range: _FormulaRange, cell: Cell) -> None:
    """Refuse a changed cell in a range, unless its first cell was replaced before in this call."""
    first_cell, _, area = formula_range
    if not area.min_col <= cell.column <= area.max_col or formula_range.is_replaced():
        return
    raise OfficeToolError(
        f"Nothing was written: cell {cell.coordinate} is inside {area.coord}, the range of the "
        f"array formula or data table in {first_cell.coordinate}. A part of such a range can't "
        "change, also not with overwrite=true. Write somewhere else, or replace the whole range: "
        f"write it from {first_cell.coordinate} on with overwrite=true."
    )


def _check_overwrite(replaced: int, listed: list[str]) -> None:
    if not replaced:
        return
    more = f" and {replaced - len(listed)} more" if replaced > len(listed) else ""
    raise OfficeToolError(
        f"Nothing was written: {replaced} filled cell(s) would be replaced: {', '.join(listed)}"
        f"{more}. To replace them, pass overwrite=true. To add rows after the last filled row, "
        "leave out start_cell. To add a row above a total, write the new row and the total row "
        "again with overwrite=true. A total formula also needs allow_formulas=true, and ranges "
        "that cover the new row."
    )


def _grow_tables(sheet, written: CellRange) -> None:
    """Make rows that were written directly under an Excel table part of it, like Excel does."""
    areas = [(table, CellRange(table.ref)) for table in sheet.tables.values()]
    for table, area in areas:
        is_beside = written.max_col < area.min_col or written.min_col > area.max_col
        if is_beside or not written.min_row <= area.max_row + 1 <= written.max_row:
            continue
        if table.totalsRowCount:
            raise OfficeToolError(
                f"Nothing was written: table '{table.displayName}' ends with a totals row in row "
                f"{area.max_row}, and this tool can't add rows to such a table. Pass start_cell "
                "to write somewhere else."
            )
        if written.min_col != area.min_col or written.max_col > area.max_col:
            continue
        area.expand(down=written.max_row - area.max_row)
        # Excel calls a file with overlapping tables damaged.
        if all(area.isdisjoint(other) for _, other in areas if other is not area):
            table.ref = area.coord
            if table.autoFilter:
                table.autoFilter.ref = area.coord


def _format_new_sheet(sheet, first_row: int) -> None:
    """Make the first row a frozen bold header and fit the columns to their content."""
    widths: dict[int, int] = {}
    for cell in filled_cells(sheet):
        if cell.row == first_row:
            cell.font = Font(bold=True)
        # The length of a formula says nothing about the length of its result.
        longest_line = 0 if cell.data_type == "f" else max(map(len, str(cell.value).split("\n")))
        widths[cell.column] = max(widths.get(cell.column, _MIN_WIDTH), longest_line + 2)
    for column, width in widths.items():
        sheet.column_dimensions[get_column_letter(column)].width = min(width, _MAX_WIDTH)
    if first_row < MAX_ROW:
        sheet.freeze_panes = f"A{first_row + 1}"


@office_tool
def main(
    file_path: str,
    rows: list,
    sheet: str | None = None,
    add_sheet: bool = False,
    start_cell: str | None = None,
    allow_formulas: bool | None = None,
    overwrite: bool = False,
) -> str:
    check_extension(file_path, ".xlsx")
    _check_rows(rows)
    kept_as_text = _check_formulas(rows, allow_formulas)
    start = _parse_cell(start_cell) if start_cell else None

    storage = OfficeStorage()
    existing = EditableWorkbook(storage, file_path) if storage.exists(file_path) else None
    if existing:
        workbook = existing.workbook
        _check_target_sheet(file_path, sheet, workbook.sheetnames, add_sheet=add_sheet)
        target = select_sheet(workbook, sheet)
    else:
        workbook = openpyxl.Workbook()
        workbook.properties.creator = "EpicStaff agent"
        workbook.remove(workbook.active)
        target = None

    is_new_sheet = target is None
    if is_new_sheet:
        title = sheet or "Sheet1"
        _check_sheet_name(title)
        target = workbook.create_sheet(title)
    with opening(file_path):
        formula_ranges = _formula_ranges(target)
    last_filled_row = max(
        [cell.row for cell in filled_cells(target)]
        + [formula_range.area.max_row for formula_range in formula_ranges],
        default=0,
    )
    first_row, first_column = start or (last_filled_row + 1, 1)
    replaced, listed = _write_rows(
        target,
        rows,
        first_row,
        first_column,
        formula_ranges,
        allow_formulas=bool(allow_formulas),
    )
    if not overwrite:
        _check_overwrite(replaced, listed)
    if is_new_sheet:
        _format_new_sheet(target, first_row)

    if existing:
        content = existing.to_bytes()
    else:
        output = io.BytesIO()
        workbook.save(output)
        content = output.getvalue()
    notice = formula_notice(workbook) + kept_as_text
    if replaced:
        notice = f" {replaced} filled cell(s) were replaced.{notice}"
    storage.write(file_path, content)

    first_cell = f"{get_column_letter(first_column)}{first_row}"
    kind = "new sheet" if is_new_sheet else "sheet"
    return (
        f"Wrote {len(rows)} row(s) to {kind} '{target.title}' of '{file_path}', starting at "
        f"cell {first_cell}.{notice}"
    )
