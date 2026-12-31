"""Markup for LibreOffice Calc files built in memory, written the way LibreOffice 26.8 saves it,
and helpers that read a stored sheet back from its raw XML, never with the tools' own code."""

import re
from datetime import datetime
from typing import NamedTuple
from xml.sax.saxutils import escape, quoteattr

from opendocument_samples import ODF_NAMESPACES, odf_package, part_xml
from openpyxl.utils import get_column_letter, range_boundaries

MAX_ROWS = 1_048_576
MAX_COLUMNS = 16_384

# ---- writing a sample ----

_VALUE_ATTRIBUTES = {
    "float": "office:value",
    "percentage": "office:value",
    "currency": "office:value",
    "date": "office:date-value",
    "time": "office:time-value",
    "boolean": "office:boolean-value",
}


class Markup(str):
    """The XML of a cell or row, and how many cells or rows of the sheet it stands for."""

    covers: int


def _markup(xml: str, covers: int) -> Markup:
    markup = Markup(xml)
    markup.covers = covers
    return markup


def paragraphs(text: str) -> str:
    """The text as LibreOffice stores it in a cell; it keeps double spaces as they are."""
    lines = escape(text).replace("\t", "<text:tab/>").split("\n")
    return "".join(f"<text:p>{line}</text:p>" for line in lines)


def cell(
    value: object = None,
    kind: str | None = None,
    *,
    style: str | None = None,
    formula: str | None = None,
    repeated: int = 1,
    shown: str | None = None,
    before: str = "",
    after: str = "",
    attributes: str = "",
) -> Markup:
    """One `table:table-cell`.

    `kind` is the value type when the Python type doesn't tell it. `shown` is the displayed text,
    `before` and `after` are the XML around it.
    """
    if kind is None and value is not None:
        kinds = {bool: "boolean", int: "float", float: "float", datetime: "date", str: "string"}
        kind = kinds[type(value)]
    stored = value
    if isinstance(value, bool):
        stored = str(value).lower()
    elif isinstance(value, datetime):
        stored = value.isoformat().removesuffix("T00:00:00")
    marks = [
        f"table:style-name={quoteattr(style)}" if style else "",
        f"table:formula={quoteattr(formula)}" if formula else "",
        attributes,
        f'office:value-type="{kind}"' if kind else "",
        f"{_VALUE_ATTRIBUTES[kind]}={quoteattr(str(stored))}" if kind in _VALUE_ATTRIBUTES else "",
        f'calcext:value-type="{kind}"' if kind else "",
        f'table:number-columns-repeated="{repeated}"' if repeated > 1 else "",
    ]
    text = paragraphs(str(stored) if shown is None else shown) if kind else ""
    opening = " ".join(["table:table-cell", *filter(None, marks)])
    return _markup(f"<{opening}>{before}{text}{after}</table:table-cell>", repeated)


def covered(repeated: int = 1) -> Markup:
    """Cells hidden under a merged cell."""
    return _markup(
        f'<table:covered-table-cell table:number-columns-repeated="{repeated}"/>', repeated
    )


def row(*cells: object, repeated: int = 1, default_style: str | None = None) -> Markup:
    """One row; like LibreOffice does, one repeated empty cell fills it up to the last column."""
    markups = [value if isinstance(value, Markup) else cell(value) for value in cells]
    markups.append(cell(repeated=MAX_COLUMNS - sum(markup.covers for markup in markups)))
    marks = 'table:style-name="ro1"'
    if default_style:
        marks += f" table:default-cell-style-name={quoteattr(default_style)}"
    if repeated > 1:
        marks += f' table:number-rows-repeated="{repeated}"'
    return _markup(f"<table:table-row {marks}>{''.join(markups)}</table:table-row>", repeated)


def header_rows(*rows: Markup) -> Markup:
    """Rows that are printed on top of every page."""
    return _markup(
        f"<table:table-header-rows>{''.join(rows)}</table:table-header-rows>",
        sum(markup.covers for markup in rows),
    )


def sheet(name: str, *rows: Markup, column_styles: tuple[str, ...] = ()) -> str:
    """One sheet; like LibreOffice does, one repeated empty row fills it up to the last row.

    `column_styles` are the default cell styles of the first columns.
    """
    filler = row(repeated=MAX_ROWS - sum(markup.covers for markup in rows))
    columns = "".join(
        f'<table:table-column table:default-cell-style-name="{style}"/>' for style in column_styles
    )
    rest = MAX_COLUMNS - len(column_styles)
    columns += f'<table:table-column table:number-columns-repeated="{rest}"/>'
    return (
        f"<table:table table:name={quoteattr(name)}>{columns}{''.join(rows)}{filler}</table:table>"
    )


def spreadsheet(*sheets: str, automatic_styles: str = "", **options) -> bytes:
    """An .ods file with these sheets."""
    row_style = '<style:style style:name="ro1" style:family="table-row"/>'
    return odf_package(
        ".ods", "".join(sheets), automatic_styles=row_style + automatic_styles, **options
    )


# ---- reading a stored file ----


def _qualified(name: str) -> str:
    prefix, local = name.split(":")
    return f"{{{ODF_NAMESPACES[prefix]}}}{local}"


_REPEATED_ROWS = _qualified("table:number-rows-repeated")
_REPEATED_COLUMNS = _qualified("table:number-columns-repeated")
_CELL_TAGS = (_qualified("table:table-cell"), _qualified("table:covered-table-cell"))


class StoredCell(NamedTuple):
    kind: str | None
    value: object
    formula: str | None
    # Its own style, or the one it takes from its row or column.
    style: str | None
    element: object


def _spreadsheet(content: bytes):
    return part_xml(content, "content.xml").find("office:body/office:spreadsheet", ODF_NAMESPACES)


def sheet_names(content: bytes) -> list[str]:
    tables = _spreadsheet(content).findall("table:table", ODF_NAMESPACES)
    return [table.get(_qualified("table:name")) for table in tables]


def _runs(elements, attribute: str, limit: int) -> list[tuple[int, int, object]]:
    """(first number, last number, element) of rows, columns or cells that can be repeated."""
    runs = []
    last = 0
    for element in elements:
        first = last + 1
        last += int(element.get(attribute, "1"))
        runs.append((first, last, element))
    assert last <= limit, f"LibreOffice drops what is after number {limit}, and this ends at {last}"
    return runs


def _at(runs, number: int):
    return next((element for first, last, element in runs if first <= number <= last), None)


def _paragraph_text(element) -> str:
    text = element.text or ""
    for child in element:
        if child.tag == _qualified("text:s"):
            text += " " * int(child.get(_qualified("text:c"), "1"))
        elif child.tag == _qualified("text:tab"):
            text += "\t"
        elif child.tag == _qualified("text:line-break"):
            text += "\n"
        else:
            text += _paragraph_text(child)
        text += child.tail or ""
    return text


def shown_text(element) -> str:
    # Direct children only: a comment in the cell has paragraphs of its own.
    return "\n".join(map(_paragraph_text, element.findall("text:p", ODF_NAMESPACES)))


def _value(element, kind: str | None) -> object:
    if kind is None:
        return None
    if kind == "string":
        return element.get(_qualified("office:string-value"), shown_text(element))
    stored = element.get(_qualified(_VALUE_ATTRIBUTES[kind]))
    if kind == "boolean":
        return {"true": True, "false": False}[stored]
    if kind == "date":
        return datetime.fromisoformat(stored)
    return stored if kind == "time" else float(stored)


def _stored_cell(element, style: str | None) -> StoredCell:
    if element is None:
        return StoredCell(None, None, None, style, None)
    kind = element.get(_qualified("office:value-type"))
    # LibreOffice trusts calcext:value-type more: with an old one a number is read as text.
    assert element.get(_qualified("calcext:value-type")) in (None, kind)
    names = {**_VALUE_ATTRIBUTES, "string": "office:string-value"}
    values = {name for name in names.values() if element.get(_qualified(name))}
    assert values <= {names.get(kind)}, "a value of another type was left in the cell"
    formula = element.get(_qualified("table:formula"))
    if formula:
        prefix = re.match(r"(\w+):=", formula)
        assert prefix and element.nsmap.get(prefix[1]) == ODF_NAMESPACES["of"], formula
    return StoredCell(kind, _value(element, kind), formula, style, element)


class StoredSheet:
    """Finds cells without expanding repeated rows and columns."""

    def __init__(self, content: bytes, name: str):
        self._content = content
        tables = _spreadsheet(content).findall("table:table", ODF_NAMESPACES)
        (table,) = [table for table in tables if table.get(_qualified("table:name")) == name]
        self._columns = _runs(
            table.iter(_qualified("table:table-column")), _REPEATED_COLUMNS, MAX_COLUMNS
        )
        self._rows = _runs(table.iter(_qualified("table:table-row")), _REPEATED_ROWS, MAX_ROWS)
        self._cells = {
            id(line): _runs(line.iterchildren(*_CELL_TAGS), _REPEATED_COLUMNS, MAX_COLUMNS)
            for _, _, line in self._rows
        }

    def cells(self, area: str) -> list[list[StoredCell]]:
        """Every cell of an area such as `A1:C3`, also the empty ones."""
        first_column, first_row, last_column, last_row = range_boundaries(area)
        return [
            [self._cell(row, column) for column in range(first_column, last_column + 1)]
            for row in range(first_row, last_row + 1)
        ]

    def cell(self, name: str) -> StoredCell:
        return self.cells(name)[0][0]

    def values(self, area: str) -> list[list[object]]:
        """The values of an area; a formula cell gives its stored formula."""
        return [[cell.formula or cell.value for cell in line] for line in self.cells(area)]

    def filled(self) -> dict[str, object]:
        """Every cell of the sheet that holds something. Not for sheets with long repeats."""
        found = {}
        for first_row, last_row, line in self._rows:
            for first, last, element in self._cells[id(line)]:
                stored = _stored_cell(element, None)
                content = stored.formula or stored.value
                if content in (None, ""):
                    continue
                assert (last_row - first_row + 1) * (last - first + 1) <= 10_000
                for row in range(first_row, last_row + 1):
                    for column in range(first, last + 1):
                        found[f"{get_column_letter(column)}{row}"] = content
        return found

    def row_count(self) -> int:
        return self._rows[-1][1]

    def _cell(self, row: int, column: int) -> StoredCell:
        line = _at(self._rows, row)
        element = None if line is None else _at(self._cells[id(line)], column)
        style = None if element is None else element.get(_qualified("table:style-name"))
        for owner in (line, _at(self._columns, column)):
            if style is None and owner is not None:
                style = owner.get(_qualified("table:default-cell-style-name"))
        return _stored_cell(element, style)


# ---- cell styles ----

BOLD = '<style:text-properties fo:font-weight="bold"/>'


def cell_style(name: str, data_style: str | None = None, *, inner: str = "") -> str:
    mark = f' style:data-style-name="{data_style}"' if data_style else ""
    return (
        f'<style:style style:name="{name}" style:family="table-cell" '
        f'style:parent-style-name="Default"{mark}>{inner}</style:style>'
    )


def _style_elements(content: bytes, xpath: str) -> dict[str, object]:
    return {
        element.get(_qualified("style:name")): element
        for part in ("styles.xml", "content.xml")
        for element in part_xml(content, part).xpath(xpath, namespaces=ODF_NAMESPACES)
    }


def _style_chain(content: bytes, name: str | None) -> list:
    """The cell style and the styles it takes the rest of its formatting from."""
    path = "//style:style[@style:family='table-cell']"
    styles = _style_elements(content, path)
    # LibreOffice ignores a parent that is an automatic style.
    named_styles = _style_elements(content, f"//office:styles{path[1:]}")
    chain = []
    while name in styles:
        chain.append(styles[name])
        styles = named_styles
        name = chain[-1].get(_qualified("style:parent-style-name"))
    return chain


def is_bold(content: bytes, stored: StoredCell) -> bool:
    for style in _style_chain(content, stored.style):
        weights = style.xpath("style:text-properties/@fo:font-weight", namespaces=ODF_NAMESPACES)
        if weights:
            return weights[0] == "bold"
    return False


_LONG = {
    "year": "YYYY",
    "month": "MM",
    "day": "DD",
    "hours": "HH",
    "minutes": "MM",
    "seconds": "SS",
}
_SHORT = {"year": "YY", "month": "M", "day": "D", "hours": "H", "minutes": "M", "seconds": "S"}


def number_format(content: bytes, stored: StoredCell) -> str | None:
    """How the cell shows its value, like `YYYY-MM-DD` or `#,##0.00`."""
    formats = _style_elements(content, "//*[@style:name][parent::office:*][not(self::style:*)]")
    names = [
        style.get(_qualified("style:data-style-name"))
        for style in _style_chain(content, stored.style)
    ]
    name = next(filter(None, names), None)
    if name is None:
        return None
    pattern = ""
    for part in formats[name]:
        tag = part.tag.split("}")[1]
        if tag in _LONG:
            is_long = part.get(_qualified("number:style")) == "long"
            pattern += (_LONG if is_long else _SHORT)[tag]
        elif tag == "number":
            decimals = int(part.get(_qualified("number:decimal-places"), "0"))
            grouped = part.get(_qualified("number:grouping")) == "true"
            pattern += ("#,##0" if grouped else "0") + ("." + "0" * decimals if decimals else "")
        else:
            pattern += part.text or ""
    return pattern


# ---- the view of a sheet, in settings.xml ----


def view_settings(sheet_name: str, rows: int) -> bytes:
    """A settings.xml in which the first rows of one sheet are frozen, as LibreOffice stores it."""
    items = "".join(
        f'<config:config-item config:name="{name}" config:type="{kind}">{value}</config:config-item>'
        for name, kind, value in [
            ("HorizontalSplitMode", "short", 0),
            ("VerticalSplitMode", "short", 2),
            ("HorizontalSplitPosition", "int", 0),
            ("VerticalSplitPosition", "int", rows),
            ("PositionTop", "int", 0),
            ("PositionBottom", "int", rows),
        ]
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?><office:document-settings '
        f'xmlns:office="{ODF_NAMESPACES["office"]}" xmlns:config="{ODF_NAMESPACES["config"]}" '
        f'xmlns:ooo="{ODF_NAMESPACES["ooo"]}" office:version="1.4"><office:settings>'
        '<config:config-item-set config:name="ooo:view-settings">'
        '<config:config-item-map-indexed config:name="Views"><config:config-item-map-entry>'
        '<config:config-item config:name="ViewId" config:type="string">view1</config:config-item>'
        '<config:config-item-map-named config:name="Tables">'
        f"<config:config-item-map-entry config:name={quoteattr(sheet_name)}>{items}"
        "</config:config-item-map-entry></config:config-item-map-named>"
        "</config:config-item-map-entry></config:config-item-map-indexed>"
        "</config:config-item-set></office:settings></office:document-settings>"
    ).encode()


def frozen_rows(content: bytes, sheet_name: str) -> int:
    items = part_xml(content, "settings.xml").xpath(
        "//config:config-item-set[@config:name='ooo:view-settings']"
        "/config:config-item-map-indexed[@config:name='Views']/config:config-item-map-entry"
        "/config:config-item-map-named[@config:name='Tables']"
        "/config:config-item-map-entry[@config:name=$sheet]/config:config-item",
        namespaces=ODF_NAMESPACES,
        sheet=sheet_name,
    )
    settings = {item.get(_qualified("config:name")): item.text for item in items}
    # 1 is a split window, 2 a frozen one.
    is_frozen = settings.get("VerticalSplitMode") == "2"
    return int(settings["VerticalSplitPosition"]) if is_frozen else 0
