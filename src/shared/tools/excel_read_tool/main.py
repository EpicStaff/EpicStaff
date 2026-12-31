import io
from collections.abc import Iterator
from dataclasses import dataclass, replace

import openpyxl
from epicstaff_common.office import (
    MAX_COLUMN,
    MAX_CONTENT_CHARACTERS,
    OfficeStorage,
    OfficeToolError,
    check_extension,
    formula_text,
    office_tool,
    opening,
    select_sheet,
    value_text,
)
from epicstaff_common.spreadsheet import (
    CellArea,
    SheetRow,
    join_sheet_names,
    parse_range,
    show_sheet,
)

# Empty cells too: a row with one cell in the last column passes 16,384 of them.
_MAX_PASSED_CELLS = 10_000_000


@dataclass
class _Row(SheetRow):
    # Formula by position in `texts`; its text stays empty until the stored value is read.
    formulas: dict[int, str]

    @property
    def shortest_length(self) -> int:
        return super().shortest_length + sum(map(len, self.formulas.values()))


def _open(content: bytes, path: str, *, stored_values: bool):
    """Open the workbook for streaming, with formulas or with the values stored for them."""
    with opening(path):
        return openpyxl.load_workbook(
            io.BytesIO(content), read_only=True, data_only=stored_values, keep_links=False
        )


def _cells_by_row(sheet, path: str, area: CellArea) -> Iterator[tuple[int, tuple]]:
    # The size a file declares can be wrong or huge, so the end of the data is what counts.
    sheet.reset_dimensions()
    last_column = None if area.last_column == MAX_COLUMN else area.last_column
    with opening(path):
        rows = sheet.iter_rows(
            min_row=area.first_row,
            max_row=area.last_row,
            min_col=area.first_column,
            max_col=last_column,
        )
        yield from enumerate(rows, start=area.first_row)


def _collect_rows(sheet, path: str, area: CellArea, max_rows: int) -> tuple[list[_Row], int | None]:
    """Read the rows that hold something, up to one more than fits in the answer.

    The extra row tells where to read on from.

    Returns:
        The rows, and the row number to read on from when the sheet has too many cells for one call.
    """
    rows = []
    characters = 0
    passed_cells = 0
    for number, cells in _cells_by_row(sheet, path, area):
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


def _add_formula_results(sheet, path: str, area: CellArea, rows: list[_Row]) -> None:
    """Fill in the formula cells as `value (=formula)`."""
    rows_with_formulas = {row.number: row for row in rows if row.formulas}
    read = replace(area, first_row=min(rows_with_formulas), last_row=max(rows_with_formulas))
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
    area = parse_range(cell_range)

    content = OfficeStorage().read(file_path, limits_xml=False)
    workbook = _open(content, file_path, stored_values=False)
    sheet_names = join_sheet_names(workbook.sheetnames)
    selected = select_sheet(workbook, sheet)
    if selected is None:
        raise OfficeToolError(
            f"'{file_path}' has no sheet named '{sheet}'. Its sheets: {sheet_names}"
        )
    title = selected.title

    rows, next_row = _collect_rows(selected, file_path, area, max_rows)
    if any(row.formulas for row in rows):
        # One workbook at a time: each holds every text of the file in memory.
        del workbook, selected
        values_workbook = _open(content, file_path, stored_values=True)
        _add_formula_results(values_workbook[title], file_path, area, rows)

    return show_sheet(sheet_names, title, rows, cell_range, area, max_rows, next_row)
