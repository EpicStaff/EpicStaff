from collections.abc import Iterator

from epicstaff_common.calc_formulas import shown_formula
from epicstaff_common.office import (
    MAX_CONTENT_CHARACTERS,
    OfficeStorage,
    OfficeToolError,
    check_extension,
    office_tool,
    opening,
    value_text,
)
from epicstaff_common.opendocument import Package, odf_name
from epicstaff_common.opendocument_cells import (
    FORMULA,
    ROW,
    SHEET,
    SHEET_NAME,
    cell_runs,
    cell_value,
    is_sheet,
    row_count,
)
from epicstaff_common.spreadsheet import (
    CellArea,
    SheetRow,
    join_sheet_names,
    parse_range,
    show_sheet,
)
from lxml import etree

_SPREADSHEET = odf_name("office:spreadsheet")
_CHUNK_BYTES = 64 * 1024


class _SheetReader:
    """Collects the rows that hold something, up to one more than fits in the answer.

    The extra row tells where to read on from.
    """

    def __init__(self, area: CellArea, max_rows: int) -> None:
        self.rows: list[SheetRow] = []
        self._area = area
        self._max_rows = max_rows
        self._characters = 0
        self._is_full = False

    def read(self, first_row: int, last_row: int, row) -> None:
        """Read an element that stands for all rows from the first to the last."""
        first_row = max(first_row, self._area.first_row)
        last_row = min(last_row, self._area.last_row)
        if self._is_full or first_row > last_row:
            return
        texts = self._texts(row)
        if not texts:
            return
        for number in range(first_row, last_row + 1):
            self.rows.append(SheetRow(number, texts))
            if len(self.rows) > self._max_rows or self._characters > MAX_CONTENT_CHARACTERS:
                self._is_full = True
                return
            self._characters += self.rows[-1].shortest_length

    def _texts(self, row) -> list[str]:
        texts: list[str] = []
        for cell in cell_runs(row):
            first = max(cell.first, self._area.first_column)
            last = min(cell.last, self._area.last_column)
            text = _cell_text(cell.element) if first <= last else ""
            if text:
                texts += [""] * (first - self._area.first_column - len(texts))
                texts += [text] * (last - first + 1)
        return texts


def _cell_text(cell) -> str:
    value = cell_value(cell)
    text = value_text(value)
    if FORMULA not in cell.attrib:
        return text
    formula = value_text(shown_formula(cell.get(FORMULA)))
    return f"{formula} (not calculated)" if value is None else f"{text} ({formula})".lstrip()


def _parse_events(package: Package) -> Iterator[tuple[str, object]]:
    """Yield the start and the end of every sheet and row, while the file is being parsed."""
    # Not iterparse: it can't open a file that uses one xml:id twice.
    parser = etree.XMLPullParser(
        ("start", "end"),
        tag=(_SPREADSHEET, SHEET, ROW),
        resolve_entities=False,
        collect_ids=False,
    )
    with package.open_content() as content:
        while chunk := content.read(_CHUNK_BYTES):
            parser.feed(chunk)
            yield from parser.read_events()
    parser.close()


def _read_sheet(package: Package, sheet: str | None, reader: _SheetReader) -> tuple[list[str], str]:
    """Show the rows of one sheet to the reader, and keep nothing of the file in memory.

    Returns:
        The names of all sheets, and the name of the sheet that was read.
    """
    names = []
    title = None
    is_read = is_spreadsheet = False
    last_row = 0
    for event, element in _parse_events(package):
        if element.tag == _SPREADSHEET:
            is_spreadsheet = True
        elif element.tag == ROW:
            if event == "end":
                if is_read:
                    first_row = last_row + 1
                    last_row += row_count(element)
                    reader.read(first_row, last_row, element)
                _let_go(element)
        # A table deeper in the file, such as the data of a link, isn't a sheet.
        elif element.getparent().tag == _SPREADSHEET:
            if event == "end":
                is_read = False
                _let_go(element)
            elif is_sheet(element):
                name = element.get(SHEET_NAME, "")
                names.append(name)
                is_read = title is None and (not sheet or name.lower() == sheet.lower())
                if is_read:
                    title = name
    if not is_spreadsheet:
        raise ValueError("the content is of another kind")
    if title is None:
        raise OfficeToolError(
            f"'{package.path}' has no sheet named '{sheet}'. Its sheets: {join_sheet_names(names)}"
        )
    return names, title


def _let_go(element) -> None:
    """Free the memory of an element that was read, and of everything before it."""
    element.clear()
    parent = element.getparent()
    while element.getprevious() is not None:
        del parent[0]


@office_tool
def main(
    file_path: str,
    sheet: str | None = None,
    cell_range: str | None = None,
    max_rows: int = 200,
) -> str:
    check_extension(file_path, ".ods")
    if max_rows < 1:
        raise OfficeToolError(f"max_rows must be >= 1, got {max_rows}.")
    area = parse_range(cell_range)

    package = Package(file_path, OfficeStorage().read(file_path, limits_xml=False))
    reader = _SheetReader(area, max_rows)
    with opening(file_path):
        names, title = _read_sheet(package, sheet, reader)
    return show_sheet(join_sheet_names(names), title, reader.rows, cell_range, area, max_rows)
