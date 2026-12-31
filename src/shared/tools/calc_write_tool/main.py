import re
from datetime import date, datetime, time

from epicstaff_common.calc_formulas import shown_formula, stored_formula
from epicstaff_common.office import (
    MAX_ROW,
    CellInput,
    OfficeStorage,
    OfficeToolError,
    cell_input,
    check_extension,
    clean_text,
    office_tool,
    value_text,
)
from epicstaff_common.opendocument import (
    COVERED_CELL,
    Package,
    odf_element,
    odf_name,
    open_package,
    save_package,
)
from epicstaff_common.opendocument_cells import (
    COLUMN,
    DEFAULT_CELL_STYLE,
    FORMULA,
    STYLE,
    Sheet,
    Spreadsheet,
    array_area,
    cell_cursor,
    cell_value,
)
from epicstaff_common.spreadsheet import (
    CellArea,
    ReplacedCells,
    check_formulas,
    check_rows,
    check_target_sheet,
    column_letters,
    parse_cell,
    write_answer,
    written_area,
)

_MAX_SHEET_NAME_CHARACTERS = 255
_MIN_WIDTH = 9
_MAX_WIDTH = 60
_CENTIMETERS_PER_CHARACTER = 0.2
_BOLD = (
    '<style:text-properties fo:font-weight="bold" style:font-weight-asian="bold" '
    'style:font-weight-complex="bold"/>'
)
_SETTINGS = "settings.xml"
_OOO_NAMESPACE = "http://openoffice.org/2004/office"


def _check_sheet_name(name: str) -> None:
    if (
        not name.strip()
        or len(name) > _MAX_SHEET_NAME_CHARACTERS
        or re.search(r"[\\/*?:\[\]\n\t]", name)
        or name.startswith("'")
        or name.endswith("'")
        or name != clean_text(name)
    ):
        raise OfficeToolError(
            f"'{name}' is not a valid sheet name. LibreOffice allows 1 to 255 characters, without "
            "\\ / * ? : [ ] and without ' at the start or end."
        )


def _used_cells(sheet: Sheet) -> tuple[int, list[CellArea]]:
    """Return the last row that holds something, and the areas that array formulas fill."""
    last_filled_row = 0
    array_areas = []
    for row, cell in sheet.cells():
        area = array_area(row, cell)
        if area:
            array_areas.append(area)
            last_filled_row = max(last_filled_row, area.last_row)
        elif row.last > last_filled_row and _content(cell.element) is not None:
            last_filled_row = row.last
    return last_filled_row, array_areas


def _content(cell) -> tuple[str, object] | None:
    """Return what a cell holds with its type, which tells 1 from TRUE and a formula from text."""
    if cell is None:
        return None
    if FORMULA in cell.attrib:
        return "formula", shown_formula(cell.get(FORMULA))
    return _typed(cell_value(cell))


def _typed(value: object) -> tuple[str, object] | None:
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        return "boolean", value
    if isinstance(value, int | float):
        # 0.30000000000000004 is read as 0.3, and has to be the same when it is written back.
        return "number", float(f"{value:.15g}")
    if isinstance(value, date) and not isinstance(value, datetime):
        value = datetime.combine(value, time.min)
    return type(value).__name__, value


def _new_value(value: object, *, allow_formulas: bool) -> CellInput:
    new = cell_input(value, allow_formula=allow_formulas)
    return new._replace(value=stored_formula(new.value)) if new.is_formula else new


def _write_rows(
    sheet: Sheet,
    rows: list[list],
    written: CellArea,
    array_areas: list[CellArea],
    *,
    allow_formulas: bool,
) -> ReplacedCells:
    array_areas = [area for area in array_areas if area.overlaps(written)]
    replaced = ReplacedCells()
    sheet_rows = sheet.row_cursor()
    for row_number, values in enumerate(rows, start=written.first_row):
        cells = cell_cursor(sheet_rows.find(row_number))
        changes = []
        for column, value in enumerate(values, start=written.first_column):
            cell = cells.find(column)
            name = f"{column_letters(column)}{row_number}"
            if cell is not None and cell.tag == COVERED_CELL:
                if value in (None, ""):
                    continue
                raise OfficeToolError(
                    f"Cell {name} of sheet '{sheet.name}' is inside merged cells, where only the "
                    "top left cell can hold a value. Nothing was written."
                )
            new = _new_value(value, allow_formulas=allow_formulas)
            before = _content(cell)
            after = ("formula", shown_formula(new.value)) if new.is_formula else _typed(new.value)
            if before == after:
                continue
            _check_array_areas(array_areas, row_number, column, name)
            if before is not None:
                replaced.add(name, value_text(before[1]))
            changes.append((column, new))
        if changes:
            row = sheet_rows.split_off(row_number)
            cells = cell_cursor(row)
            for column, new in changes:
                sheet.write(row, cells.split_off(column), column, new)
    return replaced


def _check_array_areas(areas: list[CellArea], row: int, column: int, name: str) -> None:
    """Refuse to change a part of an array formula; without its first cell the rest is free."""
    area = next((area for area in areas if area.contains(row, column)), None)
    if area is None:
        return
    if (row, column) == (area.first_row, area.first_column):
        areas.remove(area)
        return
    first_cell = f"{column_letters(area.first_column)}{area.first_row}"
    raise OfficeToolError(
        f"Nothing was written: cell {name} is inside {area.name}, the range of the array formula "
        f"in {first_cell}. A part of such a range can't change, also not with overwrite=true. "
        "Write somewhere else, or replace the whole range: write it from "
        f"{first_cell} on with overwrite=true."
    )


# ---- a new sheet ----


def _add_sheet(spreadsheet: Spreadsheet, package: Package, name: str, first_row: int) -> Sheet:
    """Add a sheet whose first row is a frozen bold header."""
    _check_sheet_name(name)
    sheet = spreadsheet.add_sheet(name)
    bold = package.automatic_style("table-cell", _BOLD, parent="Default")
    sheet.row_cursor().split_off(first_row).set(DEFAULT_CELL_STYLE, bold)
    if first_row < MAX_ROW:
        _freeze_rows(package, name, first_row)
    return sheet


def _freeze_rows(package: Package, sheet_name: str, rows: int) -> None:
    if package.root(_SETTINGS) is None:
        package.add_part(_SETTINGS, odf_element('<office:document-settings office:version="1.3"/>'))
    settings = package.root(_SETTINGS)
    package.mark_changed(settings)
    element = _child(settings, "office:settings")
    element = _child(element, "config:config-item-set", "ooo:view-settings")
    element = _child(element, "config:config-item-map-indexed", "Views")
    element = _child(element, "config:config-item-map-entry")
    element = _child(element, "config:config-item-map-named", "Tables")
    element = _child(element, "config:config-item-map-entry", sheet_name)
    for name, kind, value in (
        ("VerticalSplitMode", "short", 2),
        ("VerticalSplitPosition", "int", rows),
        ("ActiveSplitRange", "short", 2),
        ("PositionBottom", "int", rows),
    ):
        item = _child(element, "config:config-item", name)
        item.set(odf_name("config:type"), kind)
        item.text = str(value)


def _child(parent, tag: str, name: str | None = None):
    """Return the child of a settings element with this name, adding it when it is missing."""
    name_attribute = odf_name("config:name")
    for child in parent.iterchildren(odf_name(tag)):
        if name is None or child.get(name_attribute) == name:
            return child
    # The prefix is used in the name of the view settings.
    child = parent.makeelement(odf_name(tag), nsmap={"ooo": _OOO_NAMESPACE})
    if name is not None:
        child.set(name_attribute, name)
    parent.append(child)
    return child


def _fit_columns(sheet: Sheet, package: Package) -> None:
    widths: dict[int, int] = {}
    for _, cell in sheet.cells():
        content = _content(cell.element)
        if content is None:
            continue
        kind, value = content
        # The length of a formula says nothing about the length of its result.
        text = "" if kind == "formula" else value if kind == "str" else value_text(value)
        longest_line = max(map(len, text.split("\n")))
        widths[cell.first] = max(widths.get(cell.first, _MIN_WIDTH), longest_line + 2)
    for column in range(1, max(widths, default=0) + 1):
        element = sheet.table.makeelement(COLUMN)
        if column in widths:
            width = min(widths[column], _MAX_WIDTH) * _CENTIMETERS_PER_CHARACTER
            properties = f'<style:table-column-properties style:column-width="{width:.2f}cm"/>'
            element.set(STYLE, package.automatic_style("table-column", properties))
        sheet.table.insert(column - 1, element)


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
    check_extension(file_path, ".ods")
    check_rows(rows)
    kept_as_text = check_formulas(rows, allow_formulas)
    start = parse_cell(start_cell) if start_cell else None

    storage = OfficeStorage()
    is_new_file = not storage.exists(file_path)
    package = Package(file_path) if is_new_file else open_package(storage, file_path)
    spreadsheet = Spreadsheet(package)
    if not is_new_file:
        sheet_names = [existing.name for existing in spreadsheet.sheets]
        check_target_sheet(file_path, sheet, sheet_names, add_sheet=add_sheet)
    target = spreadsheet.find(sheet)
    is_new_sheet = target is None
    last_filled_row, array_areas = (0, []) if is_new_sheet else _used_cells(target)
    first_row, first_column = start or (last_filled_row + 1, 1)
    written = written_area(rows, first_row, first_column, "LibreOffice")
    if is_new_sheet:
        target = _add_sheet(spreadsheet, package, sheet or "Sheet1", first_row)

    replaced = _write_rows(target, rows, written, array_areas, allow_formulas=bool(allow_formulas))
    if not overwrite:
        replaced.refuse()
    if is_new_sheet:
        _fit_columns(target, package)
    answer = write_answer(
        file_path,
        target.name,
        written,
        rows,
        replaced,
        spreadsheet.finish() + kept_as_text,
        is_new_sheet=is_new_sheet,
    )
    save_package(storage, file_path, package)
    return answer
