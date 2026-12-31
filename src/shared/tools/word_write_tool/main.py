import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import takewhile

import docx
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.oxml.numbering import CT_Num
from docx.shared import RGBColor, Twips
from epicstaff_common.office import (
    OfficeStorage,
    OfficeToolError,
    check_extension,
    clean_text,
    office_tool,
    open_document,
    save_document,
)
from markdown_it import MarkdownIt

_MODES = ("create", "append", "replace")
_AUTHOR = "EpicStaff agent"

_CODE_FONT = "Courier New"
_LINK_COLOR = RGBColor(0x05, 0x63, 0xC1)
# Other addresses can start programs or open files on the reader's computer.
_LINK_ADDRESS = re.compile(r"(?:https?|mailto|tel):", re.IGNORECASE)
_BULLETS = "•◦▪"
# Word has nine list levels; deeper items stay on the last one.
_DEEPEST_LEVEL = 8
_LEVEL_INDENT = 360
_ALIGNMENTS = {
    "text-align:center": WD_ALIGN_PARAGRAPH.CENTER,
    "text-align:right": WD_ALIGN_PARAGRAPH.RIGHT,
}


def _parse(content: str) -> list:
    # lheading is off, so "---" under a line of text is a page break, not a heading. Above
    # maxNesting the parser drops content without a word; its own limit is 20.
    parser = MarkdownIt("commonmark", {"html": False, "maxNesting": 200})
    return parser.enable(["table", "strikethrough"]).disable("lheading").parse(content)


@dataclass
class _List:
    is_numbered: bool
    # The Word list its items belong to; None when the items get text markers instead.
    number_id: int | None
    items: int = 0
    is_marker_due: bool = False


class _Numbering:
    """Adds real Word lists to a document that has a numbering part."""

    def __init__(self, document):
        self._root = next(
            (
                relationship.target_part.element
                for relationship in document.part.rels.values()
                if relationship.reltype == RELATIONSHIP_TYPE.NUMBERING
            ),
            None,
        )
        self.is_available = self._root is not None
        self._definitions: dict[bool, int] = {}
        if self.is_available:
            self._last_number_id = max(map(int, self._root.xpath("w:num/@w:numId")), default=0)

    def new_list(self, is_numbered: bool, level: int) -> int:
        """Return the id of a new list; a numbered one starts at 1 on `level`."""
        if is_numbered not in self._definitions:
            self._definitions[is_numbered] = self._add_definition(is_numbered)
        self._last_number_id += 1
        number = CT_Num.new(self._last_number_id, self._definitions[is_numbered])
        if is_numbered:
            # Lists that share a definition go on counting unless told to start over.
            number.add_lvlOverride(level).add_startOverride(1)
        self._root._insert_num(number)
        return self._last_number_id

    def _add_definition(self, is_numbered: bool) -> int:
        ids = map(int, self._root.xpath("w:abstractNum/@w:abstractNumId"))
        definition_id = max(ids, default=-1) + 1
        levels = "".join(
            f'<w:lvl w:ilvl="{level}"><w:start w:val="1"/>'
            f'<w:numFmt w:val="{"decimal" if is_numbered else "bullet"}"/>'
            f'<w:lvlText w:val="{f"%{level + 1}." if is_numbered else _bullet(level)}"/>'
            f'<w:lvlJc w:val="left"/><w:pPr><w:ind w:left="{_text_indent(level)}" '
            f'w:hanging="{_LEVEL_INDENT}"/></w:pPr></w:lvl>'
            for level in range(_DEEPEST_LEVEL + 1)
        )
        definition = parse_xml(
            f'<w:abstractNum {nsdecls("w")} w:abstractNumId="{definition_id}">'
            f'<w:multiLevelType w:val="hybridMultilevel"/>{levels}</w:abstractNum>'
        )
        # The schema wants every definition before the first list that uses one.
        first_number = self._root.find(qn("w:num"))
        if first_number is None:
            self._root.append(definition)
        else:
            first_number.addprevious(definition)
        return definition_id


def _bullet(level: int) -> str:
    return _BULLETS[level % len(_BULLETS)]


def _text_indent(level: int) -> int:
    return _LEVEL_INDENT * (level + 2)


class _MarkdownWriter:
    """Adds parsed Markdown to the end of a document, with the styles the document has."""

    def __init__(self, document):
        self._document = document
        self._styles = {
            style.name: style for style in document.styles if style.type == WD_STYLE_TYPE.PARAGRAPH
        }
        self._numbering = _Numbering(document)
        self._lists: list[_List] = []
        self._quote_depth = 0

    def write(self, parsed: list) -> None:
        tokens = iter(parsed)
        paragraph = None
        is_bold = False
        for token in tokens:
            match token.type:
                case "paragraph_open":
                    paragraph = self._add_paragraph("Quote" if self._quote_depth else None)
                    is_bold = False
                case "heading_open":
                    level = int(token.tag[1])
                    paragraph = self._add_heading(level)
                    is_bold = f"Heading {level}" not in self._styles
                case "inline":
                    self._add_inline(paragraph, token.children, is_bold=is_bold)
                case "fence" | "code_block":
                    code = self._add_paragraph(None).add_run(token.content.rstrip("\n"))
                    code.font.name = _CODE_FONT
                case "hr":
                    self._document.add_page_break()
                case "blockquote_open":
                    self._quote_depth += 1
                case "blockquote_close":
                    self._quote_depth -= 1
                case "bullet_list_open" | "ordered_list_open":
                    self._open_list(is_numbered=token.type == "ordered_list_open")
                case "bullet_list_close" | "ordered_list_close":
                    self._lists.pop()
                case "list_item_open":
                    self._lists[-1].items += 1
                    self._lists[-1].is_marker_due = True
                case "list_item_close":
                    if self._lists[-1].is_marker_due:
                        self._add_paragraph(None)
                case "table_open":
                    self._add_table(takewhile(lambda part: part.type != "table_close", tokens))

    def _open_list(self, *, is_numbered: bool) -> None:
        style = "List Number" if is_numbered else "List Bullet"
        number_id = None
        if style in self._styles and self._numbering.is_available:
            level = min(len(self._lists), _DEEPEST_LEVEL)
            number_id = self._numbering.new_list(is_numbered, level)
        self._lists.append(_List(is_numbered, number_id))

    def _add_paragraph(self, style: str | None):
        """Add a paragraph in the given style, and as a list item where one is open."""
        paragraph = self._document.add_paragraph()
        if style in self._styles:
            paragraph.style = self._styles[style]
        if self._lists:
            self._put_in_list(paragraph, has_own_style=style in self._styles)
        elif style == "Quote" and style not in self._styles:
            paragraph.add_run("> " * self._quote_depth)
        return paragraph

    def _put_in_list(self, paragraph, *, has_own_style: bool) -> None:
        level = min(len(self._lists) - 1, _DEEPEST_LEVEL)
        current = self._lists[-1]
        if current.is_marker_due and current.number_id is not None:
            if not has_own_style:
                style = "List Number" if current.is_numbered else "List Bullet"
                paragraph.style = self._styles[style]
            numbering = paragraph._p.get_or_add_pPr().get_or_add_numPr()
            numbering.get_or_add_ilvl().val = level
            numbering.get_or_add_numId().val = current.number_id
        else:
            paragraph.paragraph_format.left_indent = Twips(_text_indent(level))
            if current.is_marker_due:
                paragraph.paragraph_format.first_line_indent = Twips(-_LEVEL_INDENT)
                marker = f"{current.items}." if current.is_numbered else _bullet(level)
                paragraph.add_run(f"{marker}\t")
        current.is_marker_due = False

    def _add_heading(self, level: int):
        style = f"Heading {level}"
        paragraph = self._add_paragraph(style)
        if style not in self._styles:
            # Keeps the heading in Word's navigation; `write` makes its text bold.
            outline_level = OxmlElement("w:outlineLvl", {qn("w:val"): str(level - 1)})
            paragraph._p.get_or_add_pPr().insert_element_before(
                outline_level, "w:divId", "w:cnfStyle", "w:rPr", "w:sectPr", "w:pPrChange"
            )
        return paragraph

    def _add_table(self, tokens: Iterable) -> None:
        rows: list[list] = []
        for token in tokens:
            if token.type == "tr_open":
                rows.append([])
            elif token.type in ("th_open", "td_open"):
                alignment = _ALIGNMENTS.get(token.attrGet("style"))
            elif token.type == "inline":
                rows[-1].append((token.children, alignment))

        # Word joins two tables that have nothing between them.
        blocks = self._document.element.body.xpath("*[not(self::w:sectPr)]")
        if blocks and blocks[-1].tag == qn("w:tbl"):
            self._document.add_paragraph()

        # python-docx needs section settings to know how wide a table can be.
        self._document.element.body.get_or_add_sectPr()
        table = self._document.add_table(len(rows), len(rows[0]))
        self._add_borders(table)
        for row_index, (row, cells) in enumerate(zip(table.rows, rows, strict=True)):
            for cell, (children, alignment) in zip(row.cells, cells, strict=True):
                paragraph = cell.paragraphs[0]
                paragraph.alignment = alignment
                self._add_inline(paragraph, children, is_bold=row_index == 0)
        table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))

    def _add_borders(self, table) -> None:
        for style in self._document.styles:
            if style.type == WD_STYLE_TYPE.TABLE and style.name == "Table Grid":
                table.style = style
                return
        sides = "".join(
            f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
            for side in ("top", "left", "bottom", "right", "insideH", "insideV")
        )
        table._tbl.tblPr.insert_element_before(
            parse_xml(f"<w:tblBorders {nsdecls('w')}>{sides}</w:tblBorders>"),
            "w:shd",
            "w:tblLayout",
            "w:tblCellMar",
            "w:tblLook",
            "w:tblCaption",
            "w:tblDescription",
        )

    def _add_inline(self, paragraph, tokens: list, *, is_bold: bool) -> None:
        depths = Counter()
        link = None
        unlinked_address = ""

        def add_run(text: str, *, is_code: bool = False) -> None:
            run = paragraph.add_run(text)
            run.bold = is_bold or depths["strong"] > 0 or None
            run.italic = depths["em"] > 0 or None
            run.font.strike = depths["s"] > 0 or None
            if is_code:
                run.font.name = _CODE_FONT
            if link is not None:
                run.font.color.rgb = _LINK_COLOR
                run.underline = True
                link.append(run._r)

        for token in tokens:
            match token.type:
                case "text":
                    add_run(token.content)
                case "code_inline":
                    add_run(token.content, is_code=True)
                case "softbreak":
                    add_run(" ")
                case "hardbreak":
                    add_run("\n")
                case "image":
                    add_run(f"![{token.content}]({token.attrGet('src')})")
                case "link_open":
                    address = token.attrGet("href")
                    if _LINK_ADDRESS.match(address):
                        link = self._add_link(paragraph, address)
                    else:
                        unlinked_address = address
                case "link_close":
                    if unlinked_address:
                        add_run(f" ({unlinked_address})")
                    link = None
                    unlinked_address = ""
                case "strong_open" | "em_open" | "s_open":
                    depths[token.type.removesuffix("_open")] += 1
                case "strong_close" | "em_close" | "s_close":
                    depths[token.type.removesuffix("_close")] -= 1

    def _add_link(self, paragraph, url: str):
        relationship_id = self._document.part.relate_to(
            url, RELATIONSHIP_TYPE.HYPERLINK, is_external=True
        )
        link = OxmlElement("w:hyperlink", {qn("r:id"): relationship_id})
        paragraph._p.append(link)
        return link


def _new_document():
    document = docx.Document()
    # python-docx's own template says it was made by python-docx in 2013.
    properties = document.core_properties
    properties.author = _AUTHOR
    properties.comments = ""
    properties.created = properties.modified = datetime.now(UTC).replace(tzinfo=None)
    return document


@office_tool
def main(file_path: str, content: str, mode: str = "create") -> str:
    check_extension(file_path, ".docx")
    if mode not in _MODES:
        raise OfficeToolError(f"mode must be one of {', '.join(_MODES)}, got '{mode}'.")
    content = clean_text(content)
    if not content.strip():
        raise OfficeToolError("content is empty, so there is nothing to write.")

    storage = OfficeStorage()
    if mode == "create" and storage.exists(file_path):
        raise OfficeToolError(
            f"'{file_path}' already exists. Pass mode=append to add to it, mode=replace to "
            "overwrite it, or choose another file_path."
        )
    document = open_document(storage, file_path) if mode == "append" else _new_document()
    _MarkdownWriter(document).write(_parse(content))
    save_document(storage, file_path, document)

    if mode == "append":
        return f"Added the content to the end of '{file_path}'."
    return f"Wrote a new Word document to '{file_path}'."
