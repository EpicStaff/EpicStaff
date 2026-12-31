"""The sheets and cells of a LibreOffice Calc file.

One element can stand for a million equal rows or cells. Nothing here expands them: they are
read as a count, and split only where a cell changes.
"""

import re
from collections.abc import Callable, Iterable, Iterator
from copy import deepcopy
from datetime import date, datetime, timedelta
from functools import cached_property
from itertools import groupby
from typing import NamedTuple

from epicstaff_common.office import (
    MAX_COLUMN,
    MAX_ROW,
    CellInput,
    opening,
    remove_element,
    value_text,
)
from epicstaff_common.opendocument import (
    CELL_VALUES,
    COMMENT,
    CONTENT,
    COVERED_CELL,
    STYLES,
    TABLE_CELL,
    VALUE_TYPE,
    Package,
    TextPiece,
    odf_element,
    odf_name,
    store_text,
    text_pieces,
)
from epicstaff_common.spreadsheet import CellArea

SHEET = odf_name("table:table")
SHEET_NAME = odf_name("table:name")
ROW = odf_name("table:table-row")
COLUMN = odf_name("table:table-column")
FORMULA = odf_name("table:formula")
DEFAULT_CELL_STYLE = odf_name("table:default-cell-style-name")
STYLE = odf_name("table:style-name")
COLUMN_COUNT = odf_name("table:number-columns-repeated")
PARAGRAPH = odf_name("text:p")

_CELLS = (TABLE_CELL, COVERED_CELL)
_ROW_COUNT = odf_name("table:number-rows-repeated")
_ROW_GROUPS = tuple(
    odf_name(f"table:table-{name}") for name in ("header-rows", "rows", "row-group")
)
_COLUMN_GROUPS = tuple(
    odf_name(f"table:table-{name}") for name in ("header-columns", "columns", "column-group")
)
_ARRAY_ROWS = odf_name("table:number-matrix-rows-spanned")
_ARRAY_COLUMNS = odf_name("table:number-matrix-columns-spanned")

# LibreOffice trusts it more than the standard value type, so an old one must not stay.
_LIBREOFFICE_TYPE = odf_name("calcext:value-type")
_NUMBER = odf_name("office:value")
_DATE = odf_name("office:date-value")
_TIME = odf_name("office:time-value")
_BOOLEAN = odf_name("office:boolean-value")
_STRING = odf_name("office:string-value")
_DURATION = re.compile(r"(-?)PT([0-9]{1,9})H([0-9]{1,9})M([0-9]+(?:\.[0-9]+)?)S")
_BEFORE_TEXT = (COMMENT, odf_name("table:cell-range-source"), odf_name("table:detective"))


class Run(NamedTuple):
    """The neighbouring rows, columns or cells that one element stands for."""

    first: int
    last: int
    element: object


def _count(element, attribute: str) -> int:
    return max(int(element.get(attribute, "1")), 1)


def _runs(elements: Iterable, attribute: str, limit: int) -> Iterator[Run]:
    last = 0
    for element in elements:
        first = last + 1
        if first > limit:
            return
        last = min(last + _count(element, attribute), limit)
        yield Run(first, last, element)


def _set_count(element, attribute: str, count: int) -> None:
    if count > 1:
        element.set(attribute, str(count))
    else:
        element.attrib.pop(attribute, None)


def _split(run: Run, attribute: str, last: int) -> tuple[Run, Run]:
    """Split a run in two; the old element keeps the part after `last`."""
    first_part = deepcopy(run.element)
    _set_count(first_part, attribute, last - run.first + 1)
    _set_count(run.element, attribute, run.last - last)
    run.element.addprevious(first_part)
    return Run(run.first, last, first_part), Run(last + 1, run.last, run.element)


def row_count(row) -> int:
    return _count(row, _ROW_COUNT)


def cell_runs(row) -> Iterator[Run]:
    return _runs(row.iterchildren(*_CELLS), COLUMN_COUNT, MAX_COLUMN)


# ---- the content of a cell ----


def cell_value(cell) -> object:
    """Return a number, boolean, date or text; a time is a text like `14:30:00`.

    The stored value counts, not the displayed text. None is a cell without any.
    """
    kind = cell.get(_LIBREOFFICE_TYPE) or cell.get(VALUE_TYPE)
    if kind in ("float", "percentage", "currency") and _NUMBER in cell.attrib:
        return float(cell.get(_NUMBER))
    if kind == "boolean" and _BOOLEAN in cell.attrib:
        return cell.get(_BOOLEAN) == "true"
    if kind == "date" and _DATE in cell.attrib:
        return _moment(cell.get(_DATE))
    if kind == "time" and _TIME in cell.attrib:
        return _clock_time(cell.get(_TIME))
    # The formula of a cell of kind "error" has an empty string value; its text is the error.
    if kind == "string" and _STRING in cell.attrib:
        return cell.get(_STRING)
    lines = [_paragraph_text(paragraph) for paragraph in cell.iterchildren(PARAGRAPH)]
    return "\n".join(lines) if lines or kind == "string" else None


def _moment(stored: str) -> datetime | str:
    try:
        # A calculated 14:30 can be stored as 14:29:59.999999999.
        moment = datetime.fromisoformat(stored) + timedelta(milliseconds=500)
    except (ValueError, OverflowError):  # a year Python doesn't have
        return stored
    return moment.replace(microsecond=0)


def _clock_time(stored: str) -> str:
    match = _DURATION.fullmatch(stored)
    if match is None:
        return stored
    sign, hours, minutes, seconds = match.groups()
    total_minutes, second = divmod(
        round(int(hours) * 3600 + int(minutes) * 60 + float(seconds)), 60
    )
    hour, minute = divmod(total_minutes, 60)
    return f"{sign}{hour:02}:{minute:02}:{second:02}"


def _paragraph_text(paragraph) -> str:
    if not len(paragraph):
        return paragraph.text or ""
    return "".join(piece.text for piece in text_pieces(paragraph, collapses=False))


def set_value(cell, value: CellInput) -> None:
    """Give a cell other content; its comment, drawings, format and validation stay.

    Args:
        value: A formula has to be in its stored form.
    """
    _remove_value(cell)
    for name in (FORMULA, _ARRAY_ROWS, _ARRAY_COLUMNS):
        cell.attrib.pop(name, None)
    content = value.value
    if value.is_formula:
        cell.set(FORMULA, content)
        return
    if content is None:
        return
    if isinstance(content, bool):
        cell.set(VALUE_TYPE, "boolean")
        cell.set(_BOOLEAN, str(content).lower())
    elif isinstance(content, int | float):
        cell.set(VALUE_TYPE, "float")
        cell.set(_NUMBER, str(content))
    elif isinstance(content, date):
        cell.set(VALUE_TYPE, "date")
        cell.set(_DATE, content.isoformat())
    else:
        cell.set(VALUE_TYPE, "string")

    text = content if isinstance(content, str) else value_text(content)
    # LibreOffice reads a comment only in front of the text.
    place = sum(1 for _ in cell.iterchildren(*_BEFORE_TEXT))
    for line in reversed(text.split("\n")):
        paragraph = cell.makeelement(PARAGRAPH)
        store_text([TextPiece(paragraph, "text")], [[line]])
        cell.insert(place, paragraph)


def _remove_value(cell) -> None:
    for name in (*CELL_VALUES, VALUE_TYPE, _LIBREOFFICE_TYPE):
        if name != FORMULA:
            cell.attrib.pop(name, None)
    for text in list(cell.iterchildren(odf_name("text:*"))):
        remove_element(text)


# ---- styles ----

_PARENT_STYLE = odf_name("style:parent-style-name")
_DATA_STYLE = odf_name("style:data-style-name")
_DATE_FORMAT = (
    '<number:date-style><number:year number:style="long"/><number:text>-</number:text>'
    '<number:month number:style="long"/><number:text>-</number:text>'
    '<number:day number:style="long"/>{time}</number:date-style>'
)
_TIME_FORMAT = (
    '<number:text> </number:text><number:hours number:style="long"/><number:text>:</number:text>'
    '<number:minutes number:style="long"/><number:text>:</number:text>'
    '<number:seconds number:style="long"/>'
)


class _CellStyles:
    """Finds what a cell style shows, and makes styles that show dates."""

    def __init__(self, package: Package) -> None:
        self._package = package
        self._date_formats: dict[bool, str] = {}
        self._date_styles: dict[tuple[str | None, bool], str] = {}

    @cached_property
    def _styles(self) -> dict[str, object]:
        return self._by_name("style:style", family="table-cell")

    @cached_property
    def _dates(self) -> dict[str, object]:
        return self._by_name("number:date-style")

    def _by_name(self, tag: str, *, family: str | None = None) -> dict[str, object]:
        return {
            style.get(odf_name("style:name")): style
            # The styles of the content go last, so that they win.
            for root in map(self._package.root, (STYLES, CONTENT))
            if root is not None
            for style in root.iter(odf_name(tag))
            if style.get(odf_name("style:family")) == family
        }

    def for_date(self, name: str | None, *, with_time: bool) -> str:
        """Return a style like this one that shows dates; it is the same when it does already."""
        if self._shows_dates(name):
            return name
        key = (name, with_time)
        if key not in self._date_styles:
            style = self._styles.get(name)
            if style is not None and style.getparent().tag == odf_name("office:automatic-styles"):
                # Such a style can't be the parent of another one.
                style = deepcopy(style)
            else:
                style = odf_element('<style:style style:family="table-cell"/>')
                style.set(_PARENT_STYLE, name or "Default")
            style.set(_DATA_STYLE, self._date_format(with_time))
            self._date_styles[key] = self._package.add_automatic_style(style)
        return self._date_styles[key]

    def _shows_dates(self, name: str | None) -> bool:
        passed = set()
        while name in self._styles and name not in passed:
            passed.add(name)
            style = self._styles[name]
            if _DATA_STYLE in style.attrib:
                return style.get(_DATA_STYLE) in self._dates
            name = style.get(_PARENT_STYLE)
        return False

    def _date_format(self, with_time: bool) -> str:
        if with_time not in self._date_formats:
            markup = _DATE_FORMAT.format(time=_TIME_FORMAT if with_time else "")
            self._date_formats[with_time] = self._package.add_automatic_style(odf_element(markup))
        return self._date_formats[with_time]


# ---- sheets ----


def is_sheet(table) -> bool:
    """Tell a sheet from the copy that LibreOffice keeps of a sheet in another file.

    Such a copy is named `'file:///costs.ods'#Costs`, and the name of a sheet can't start with '.
    """
    return not table.get(SHEET_NAME, "").startswith("'")


class Cursor:
    """Finds the rows of a sheet or the cells of a row by number, moving only forward."""

    def __init__(
        self, runs: Iterator[Run], tag: str, attribute: str, append: Callable[[object], None]
    ) -> None:
        self._runs = runs
        self._tag = tag
        self._attribute = attribute
        self._append = append
        self._run = Run(1, 0, None)

    def find(self, number: int):
        """Return the element that stands for this row or cell, and maybe for others too.

        None means that the file ends before it.
        """
        while self._run.last < number:
            following = next(self._runs, None)
            if following is None:
                return None
            self._run = following
        return self._run.element

    def split_off(self, number: int):
        """Return an element that stands only for this row or cell, so that it can change."""
        if self.find(number) is None:
            if number > self._run.last + 1:
                self._add(number - self._run.last - 1)
            self._run = Run(number, number, self._add(1))
        if number > self._run.first:
            _, self._run = _split(self._run, self._attribute, number - 1)
        if number < self._run.last:
            split_off, self._run = _split(self._run, self._attribute, number)
            return split_off.element
        return self._run.element

    def _add(self, count: int):
        from lxml import etree

        element = etree.Element(self._tag)
        _set_count(element, self._attribute, count)
        self._append(element)
        return element


def cell_cursor(row) -> Cursor:
    """Return a cursor over the cells of a row; None is a row after the last one of the file."""
    if row is None:
        return Cursor(iter(()), TABLE_CELL, COLUMN_COUNT, lambda cell: None)
    return Cursor(cell_runs(row), TABLE_CELL, COLUMN_COUNT, row.append)


class Sheet:
    def __init__(self, table, styles: _CellStyles) -> None:
        self.table = table
        self.name = table.get(SHEET_NAME, "")
        self._styles = styles

    def rows(self) -> Iterator[Run]:
        return _runs(_leaves(self.table, ROW, _ROW_GROUPS), _ROW_COUNT, MAX_ROW)

    def cells(self) -> Iterator[tuple[Run, Run]]:
        """Yield each cell element with the run of its row."""
        for row in self.rows():
            for cell in cell_runs(row.element):
                yield row, cell

    def row_cursor(self) -> Cursor:
        return Cursor(self.rows(), ROW, _ROW_COUNT, self._append_row)

    def _append_row(self, row) -> None:
        # A row without cells is not allowed.
        row.append(row.makeelement(TABLE_CELL))
        tags = (ROW, *_ROW_GROUPS, COLUMN, *_COLUMN_GROUPS)
        previous = next(self.table.iterchildren(*tags, reversed=True), None)
        if previous is None:
            self.table.append(row)
        else:
            previous.addnext(row)

    @cached_property
    def _columns(self) -> list[Run]:
        columns = _leaves(self.table, COLUMN, _COLUMN_GROUPS)
        return list(_runs(columns, COLUMN_COUNT, MAX_COLUMN))

    def write(self, row, cell, column: int, value: CellInput) -> None:
        """Store a value in a cell, and show a date as a date."""
        set_value(cell, value)
        if isinstance(value.value, date):
            style = cell.get(STYLE) or row.get(DEFAULT_CELL_STYLE) or self._column_style(column)
            date_style = self._styles.for_date(style, with_time=isinstance(value.value, datetime))
            if date_style != style:
                cell.set(STYLE, date_style)

    def _column_style(self, number: int) -> str | None:
        for column in self._columns:
            if number <= column.last:
                return column.element.get(DEFAULT_CELL_STYLE)
        return None


def _leaves(container, tag: str, groups: tuple[str, ...]) -> Iterator:
    """Yield the rows or columns in a sheet, also the ones inside groups."""
    for child in container.iterchildren(tag, *groups):
        if child.tag == tag:
            yield child
        else:
            yield from _leaves(child, tag, groups)


def array_area(row: Run, cell: Run) -> CellArea | None:
    """Return the cells that the array formula in this cell fills, when it has one."""
    if _ARRAY_ROWS not in cell.element.attrib and _ARRAY_COLUMNS not in cell.element.attrib:
        return None
    last_row = row.first + _count(cell.element, _ARRAY_ROWS) - 1
    last_column = cell.first + _count(cell.element, _ARRAY_COLUMNS) - 1
    return CellArea(row.first, cell.first, min(last_row, MAX_ROW), min(last_column, MAX_COLUMN))


class Spreadsheet:
    """A Calc file opened for changes."""

    def __init__(self, package: Package) -> None:
        self._package = package
        self._styles = _CellStyles(package)
        with opening(package.path):
            package.declare_namespaces()
            _check_numbers(package.body)
        tables = filter(is_sheet, package.body.iterchildren(SHEET))
        self.sheets = [Sheet(table, self._styles) for table in tables]

    def find(self, name: str | None) -> Sheet | None:
        """Return the sheet with this name in any capitals, or the first one without a name."""
        return next(
            (sheet for sheet in self.sheets if not name or sheet.name.lower() == name.lower()), None
        )

    def add_sheet(self, name: str) -> Sheet:
        table = self._package.body.makeelement(SHEET, {SHEET_NAME: name})
        if self.sheets:
            self.sheets[-1].table.addnext(table)
        else:
            self._package.body.append(table)
        self.sheets.append(Sheet(table, self._styles))
        return self.sheets[-1]

    def finish(self) -> str:
        """Remove the results of all formulas, which may be old now.

        Returns:
            What the answer has to say about formulas, if there are any.
        """
        self._package.mark_changed(self._package.body)
        have_formulas = [_remove_results(sheet) for sheet in self.sheets]
        if not any(have_formulas):
            return ""
        return (
            "\nThe spreadsheet has formulas. They are calculated when the file is opened in "
            "LibreOffice; until then they have no value."
        )


def _check_numbers(body) -> None:
    """Raise a ValueError for a number that isn't one, so that nothing fails on it later."""
    for element in body.iter(ROW, COLUMN, *_CELLS):
        for name in (_ROW_COUNT, COLUMN_COUNT, _ARRAY_ROWS, _ARRAY_COLUMNS):
            _count(element, name)
        float(element.get(_NUMBER, "0"))


def _remove_results(sheet: Sheet) -> bool:
    """Remove the stored results of the formulas in a sheet, and tell if it has any."""
    has_formulas = False
    # The last row of the array formula that fills this column, by column.
    array_ends: dict[int, int] = {}
    for row in sheet.rows():
        array_ends = {column: end for column, end in array_ends.items() if end >= row.first}
        parts = []
        # An array formula can end in the middle of equal rows.
        while row.first < row.last and (
            ends := [end for end in array_ends.values() if row.first <= end < row.last]
        ):
            part, row = _split(row, _ROW_COUNT, min(ends))
            parts.append(part)
        for part in (*parts, row):
            for cell in cell_runs(part.element):
                if FORMULA not in cell.element.attrib:
                    continue
                has_formulas = True
                _remove_value(cell.element)
                area = array_area(part, cell)
                if area:
                    columns = range(area.first_column, area.last_column + 1)
                    array_ends.update(dict.fromkeys(columns, area.last_row))
            if array_ends:
                _remove_array_results(part, array_ends)
    return has_formulas


def _remove_array_results(row: Run, array_ends: dict[int, int]) -> None:
    for cell in cell_runs(row.element):
        if cell_value(cell.element) is None:
            continue
        columns = range(cell.first, cell.last + 1)
        # One element can hold equal values from inside and outside an array formula.
        for is_result, part in groupby(
            columns, key=lambda column: array_ends.get(column, 0) >= row.last
        ):
            *_, last = part
            values = cell
            if last < cell.last:
                values, cell = _split(cell, COLUMN_COUNT, last)
            if is_result:
                _remove_value(values.element)
