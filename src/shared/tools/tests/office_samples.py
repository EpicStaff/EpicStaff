"""Word and Excel files built in memory for the Office tool tests, and helpers that read
a stored file back with the library or its raw XML, never with the tools' own code."""

import io
import re
import zipfile
from collections import defaultdict
from collections.abc import Callable

import docx
import openpyxl
from conftest import TEST_BUCKET, load_tool_main
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, nsmap, qn
from docx.text.run import Run
from lxml import etree

# ---- running a tool and looking at storage ----


def run_tool(name: str, **arguments) -> str:
    result = load_tool_main(name).main(**arguments)
    assert isinstance(result, str)
    return result


def seed_bytes(fake_client, path: str, content: bytes) -> bytes:
    fake_client.put_object(Bucket=TEST_BUCKET, Key=path, Body=content)
    return content


def stored_bytes(fake_client, path: str) -> bytes:
    return fake_client.objects[path]["Body"]


def snapshot(fake_client) -> dict[str, bytes]:
    return {path: stored["Body"] for path, stored in fake_client.objects.items()}


def edit_zip(content: bytes, edits: dict[str, Callable[[str], str]]) -> bytes:
    """Rewrite the named text parts of an Office file; a part that is missing is created."""
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(content)) as source, zipfile.ZipFile(output, "w") as target:
        names = source.namelist()
        for name in [*names, *(name for name in edits if name not in names)]:
            data = source.read(name) if name in names else b""
            if name in edits:
                edited = edits[name](data.decode("utf-8")).encode("utf-8")
                assert edited != data, f"the edit of {name} changed nothing"
                data = edited
            target.writestr(name, data, zipfile.ZIP_DEFLATED)
    return output.getvalue()


def recode_part(content: bytes, name: str, encoding: str) -> bytes:
    """Store an XML part in another encoding, and declare that one.

    In UTF-7 it gets an entity declaration of which the bytes show no `<!`.
    """
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(content)) as source, zipfile.ZipFile(output, "w") as target:
        for part in source.namelist():
            data = source.read(part)
            if part == name:
                xml = re.sub(r"^<\?xml.*?\?>\s*", "", data.decode())
                declaration = f'<?xml version="1.0" encoding="{encoding.removesuffix("-sig")}"?>'
                if encoding == "utf-7":
                    root = re.match(r"<([\w:]+)", xml)[1]
                    entity = '+ADwAIQ-ENTITY name "text">'
                    xml = f"+ADwAIQ-DOCTYPE {root} [{entity}]>{xml.replace('+', '+-')}"
                    data = (declaration + xml).encode("ascii")
                else:
                    data = (declaration + xml).encode(encoding)
            target.writestr(part, data)
    return output.getvalue()


def part_with_namespaces(count: int, elements: int) -> str:
    """An XML part with this many elements and namespace declarations.

    The word xmlns of the last declaration starts just before 64 KB, the size of the pieces in
    which the tools read a part.
    """
    declarations = [f' xmlns:n{number}="urn:n"' for number in range(count)]
    start = '<a filling="'
    filling = 64 * 1024 - 3 - len(start) - 1 - len("".join(declarations[:-1]))
    root = f'{start}{" " * filling}"{"".join(declarations)}>'
    assert root.rindex(" xmlns") == 64 * 1024 - 3
    return f"{root}{'<b/>' * (elements - 1)}</a>"


# ---- Word ----


def docx_bytes(document) -> bytes:
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()


def open_docx(fake_client, path: str):
    return docx.Document(io.BytesIO(stored_bytes(fake_client, path)))


def add_runs(paragraph, *runs: tuple[str, str]):
    """Add one run per (text, format); format is any mix of `b` (bold) and `i` (italic)."""
    for text, letters in runs:
        run = paragraph.add_run(text)
        run.bold = True if "b" in letters else None
        run.italic = True if "i" in letters else None
    return paragraph


def word_xml(markup: str):
    """Parse one `w:` element written without its namespace declaration."""
    return parse_xml(re.sub(r"^<w:\w+", lambda tag: f"{tag[0]} {nsdecls('w')}", markup))


def tracked_insertion(text: str):
    return word_xml(
        '<w:ins w:id="901" w:author="Ann" w:date="2026-01-01T00:00:00Z">'
        f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:ins>'
    )


def tracked_deletion(text: str):
    return word_xml(
        '<w:del w:id="902" w:author="Ann" w:date="2026-01-01T00:00:00Z">'
        f'<w:r><w:delText xml:space="preserve">{text}</w:delText></w:r></w:del>'
    )


def segments(paragraph) -> list[tuple[str, str]]:
    """The visible text of a paragraph as (text, format), neighbours of one format joined."""
    joined: list[tuple[str, str]] = []
    for element in paragraph._p.iter(qn("w:r")):
        run = Run(element, paragraph)
        letters = ("b" if run.bold else "") + ("i" if run.italic else "")
        if joined and joined[-1][1] == letters:
            joined[-1] = (joined[-1][0] + run.text, letters)
        elif run.text:
            joined.append((run.text, letters))
    return joined


def paragraph_texts(document) -> list[str]:
    return [paragraph.text for paragraph in document.paragraphs]


def table_texts(table) -> list[list[str]]:
    return [[cell.text for cell in row.cells] for row in table.rows]


def _first(element, path: str):
    if element is None:
        return None
    # python-docx's own `xpath` is missing on the elements it has no class for.
    found = etree.XPath(path, namespaces=nsmap)(element)
    return found[0] if found else None


def _number(element, path: str, default=None):
    found = _first(element, path)
    return default if found is None else int(found)


def list_items(document) -> list[tuple[str, str, int, int]]:
    """The list paragraphs as Word shows them: (text, number format, number, left indent).

    Follows Word's counting: lists that share one abstract numbering go on counting,
    unless their own numbering says to start over.
    """
    numbering = document.part.numbering_part.element
    counters: dict[str, dict[int, int]] = defaultdict(dict)
    started: set[tuple[str, int]] = set()
    items = []
    for paragraph in document.paragraphs:
        style_properties = []
        style = paragraph.style
        while style is not None:
            style_properties.append(style.element.pPr)
            style = style.base_style
        properties = [paragraph._p.pPr, *style_properties]
        number_id = next(
            (found for p in properties if (found := _first(p, "w:numPr/w:numId/@w:val"))), None
        )
        if number_id in (None, "0"):
            continue
        level = next(
            (
                found
                for p in properties
                if (found := _number(p, "w:numPr/w:ilvl/@w:val")) is not None
            ),
            0,
        )
        number = _first(numbering, f'w:num[@w:numId="{number_id}"]')
        abstract_id = _first(number, "w:abstractNumId/@w:val")
        definition = _first(number, f'w:lvlOverride[@w:ilvl="{level}"]/w:lvl')
        if definition is None:
            definition = _first(
                numbering,
                f'w:abstractNum[@w:abstractNumId="{abstract_id}"]/w:lvl[@w:ilvl="{level}"]',
            )
        restart = _number(
            number, f'w:lvlOverride[@w:ilvl="{level}"]/w:startOverride/@w:val'
        )
        counter = counters[abstract_id]
        if restart is not None and (number_id, level) not in started:
            counter[level] = restart
        elif level in counter:
            counter[level] += 1
        else:
            counter[level] = _number(definition, "w:start/@w:val", 1)
        started.add((number_id, level))
        for deeper in [key for key in counter if key > level]:
            del counter[deeper]
        indents = [
            _number(p, "w:ind/@w:left | w:ind/@w:start")
            for p in (properties[0], _first(definition, "w:pPr"), *style_properties)
        ]
        items.append(
            (
                paragraph.text,
                _first(definition, "w:numFmt/@w:val"),
                counter[level],
                next((indent for indent in indents if indent is not None), 0),
            )
        )
    return items


# ---- Excel ----


def xlsx_bytes(workbook) -> bytes:
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def open_xlsx(fake_client, path: str):
    return openpyxl.load_workbook(io.BytesIO(stored_bytes(fake_client, path)))


def sheet_values(sheet) -> list[list]:
    return [list(row) for row in sheet.iter_rows(values_only=True)]


def store_formula_value(content: bytes, formula: str, value: str) -> bytes:
    """Give a formula the stored value Excel writes; openpyxl can't write one."""

    def edit(xml: str) -> str:
        return re.sub(
            rf"(<f>{re.escape(formula)}</f>)<v\s*(?:/>|></v>)", rf"\g<1><v>{value}</v>", xml
        )

    return edit_zip(content, {"xl/worksheets/sheet1.xml": edit})


SHAPE = """
<xdr:twoCellAnchor
    xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
    xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">
  <xdr:from><xdr:col>5</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>1</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from>
  <xdr:to><xdr:col>7</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>4</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:to>
  <xdr:sp macro="" textlink="">
    <xdr:nvSpPr><xdr:cNvPr id="77" name="Note 1"/><xdr:cNvSpPr/></xdr:nvSpPr>
    <xdr:spPr>
      <a:xfrm><a:off x="0" y="0"/><a:ext cx="900000" cy="500000"/></a:xfrm>
      <a:prstGeom prst="rect"><a:avLst/></a:prstGeom>
    </xdr:spPr>
    <xdr:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>Read this first</a:t></a:r></a:p></xdr:txBody>
  </xdr:sp>
  <xdr:clientData/>
</xdr:twoCellAnchor>
"""

SPARKLINE = """
<extLst>
  <ext uri="{05C60535-1F16-4fd2-B633-F4F36F0B64E0}"
      xmlns:x14="http://schemas.microsoft.com/office/spreadsheetml/2009/9/main">
    <x14:sparklineGroups xmlns:xm="http://schemas.microsoft.com/office/excel/2006/main">
      <x14:sparklineGroup>
        <x14:colorSeries rgb="FF376092"/>
        <x14:sparklines>
          <x14:sparkline><xm:f>Data!A1:C1</xm:f><xm:sqref>E1</xm:sqref></x14:sparkline>
        </x14:sparklines>
      </x14:sparklineGroup>
    </x14:sparklineGroups>
  </ext>
</extLst>
"""


def add_shape(content: bytes) -> bytes:
    """Add a text box to the first drawing; the workbook must already hold an image or chart."""
    return edit_zip(
        content,
        {
            "xl/drawings/drawing1.xml": lambda xml: re.sub(
                r"(</(?:\w+:)?wsDr>)\s*$", lambda end: SHAPE + end[1], xml
            )
        },
    )


def add_sparkline(content: bytes) -> bytes:
    return edit_zip(
        content,
        {
            "xl/worksheets/sheet1.xml": lambda xml: xml.replace(
                "</worksheet>", SPARKLINE + "</worksheet>"
            )
        },
    )


def drop_default_style(content: bytes) -> bytes:
    """What many exporters write: a workbook whose stylesheet names no cell styles."""
    return edit_zip(
        content,
        {"xl/styles.xml": lambda xml: re.sub(r"<cellStyles.*?</cellStyles>", "", xml)},
    )


def _add_part(content: bytes, name: str, content_type: str, xml: str, *, owner: str) -> bytes:
    """Add a part to the package, related to the `owner` part the way Excel does it."""
    folder, _, file_name = owner.rpartition("/")
    relationships = "http://schemas.openxmlformats.org/package/2006/relationships"
    kind = re.search(r"([A-Za-z]+)\d*\.xml$", name)[1]
    relationship = (
        f'<Relationship Id="rId_{kind}" Target="/{name}" '
        f'Type="{_RELATIONSHIP_TYPES[kind]}"/></Relationships>'
    )
    return edit_zip(
        content,
        {
            name: lambda _: xml,
            f"{folder}/_rels/{file_name}.rels": lambda rels: (
                rels or f'<Relationships xmlns="{relationships}"></Relationships>'
            ).replace("</Relationships>", relationship),
            "[Content_Types].xml": lambda types: types.replace(
                "</Types>",
                f'<Override PartName="/{name}" ContentType="{content_type}"/></Types>',
            ),
        },
    )


_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_RELATIONSHIP_TYPES = {
    "sharedStrings": (
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings"
    ),
    "calcChain": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/calcChain",
    "slicerCache": "http://schemas.microsoft.com/office/2007/relationships/slicerCache",
    "slicer": "http://schemas.microsoft.com/office/2007/relationships/slicer",
    "threadedComment": "http://schemas.microsoft.com/office/2017/10/relationships/threadedComment",
}


def add_blank_shared_string(content: bytes) -> bytes:
    """Add the list of texts that Excel cells point to; its only text, number 0, is empty."""
    return _add_part(
        content,
        "xl/sharedStrings.xml",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml",
        f'<sst xmlns="{_MAIN}"><si><t></t></si></sst>',
        owner="xl/workbook.xml",
    )


def add_calculation_chain(content: bytes) -> bytes:
    """Excel keeps this list of formula cells in every workbook that has formulas."""
    return _add_part(
        content,
        "xl/calcChain.xml",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.calcChain+xml",
        f'<calcChain xmlns="{_MAIN}"><c r="A1" i="2"/></calcChain>',
        owner="xl/workbook.xml",
    )


def add_slicer(content: bytes) -> bytes:
    x14 = "http://schemas.microsoft.com/office/spreadsheetml/2009/9/main"
    content = _add_part(
        content,
        "xl/slicerCaches/slicerCache1.xml",
        "application/vnd.ms-excel.slicerCache+xml",
        f'<slicerCacheDefinition xmlns="{x14}" name="Slicer_Item" sourceName="Item"/>',
        owner="xl/workbook.xml",
    )
    content = _add_part(
        content,
        "xl/slicers/slicer1.xml",
        "application/vnd.ms-excel.slicer+xml",
        f'<slicers xmlns="{x14}"><slicer name="Item" cache="Slicer_Item" rowHeight="241300"/>'
        "</slicers>",
        owner="xl/worksheets/sheet1.xml",
    )
    relationships = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    extension = (
        '<extLst><ext uri="{A8765BA9-456A-4dab-B4F3-ACF838C121DE}" '
        f'xmlns:x14="{x14}"><x14:slicerList><x14:slicer xmlns:r="{relationships}" '
        'r:id="rId_slicer"/></x14:slicerList></ext></extLst>'
    )
    return edit_zip(
        content,
        {
            "xl/worksheets/sheet1.xml": lambda xml: xml.replace(
                "</worksheet>", extension + "</worksheet>"
            )
        },
    )


def add_threaded_comment(content: bytes) -> bytes:
    """Turn the comment on A1 into a thread; Excel keeps the old comment as a copy for others."""
    return _add_part(
        content,
        "xl/threadedComments/threadedComment1.xml",
        "application/vnd.ms-excel.threadedcomments+xml",
        '<ThreadedComments xmlns="http://schemas.microsoft.com/office/spreadsheetml/2018/'
        'threadedcomments"><threadedComment ref="A1" dT="2026-01-01T00:00:00.00" '
        'personId="{00000000-0000-0000-0000-000000000001}" '
        'id="{00000000-0000-0000-0000-000000000002}"><text>Is this right?</text>'
        "</threadedComment></ThreadedComments>",
        owner="xl/worksheets/sheet1.xml",
    )


def add_sheet_markup(content: bytes, markup: str) -> bytes:
    """Put merged cells or links straight into the first sheet, as Excel would store them.

    openpyxl makes an object for every cell of such a range and clears the merged ones.
    """
    return edit_zip(
        content,
        {
            "xl/worksheets/sheet1.xml": lambda xml: xml.replace(
                "<pageMargins", f"{markup}<pageMargins"
            )
        },
    )


def merged_cells(cells: str) -> str:
    return f'<mergeCells count="1"><mergeCell ref="{cells}"/></mergeCells>'


def link(cells: str) -> str:
    return f'<hyperlinks><hyperlink ref="{cells}" location="Data!A1"/></hyperlinks>'
