from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import groupby

from epicstaff_common.markdown_tokens import inline_texts, parse_markdown, table_rows
from epicstaff_common.office import (
    OfficeStorage,
    OfficeToolError,
    check_extension,
    clean_text,
    office_tool,
)
from epicstaff_common.opendocument import (
    Package,
    TextPiece,
    odf_element,
    odf_name,
    open_package,
    save_package,
    store_text,
)

_MODES = ("create", "append", "replace")
_AUTHOR = "EpicStaff agent"

# ---- styles ----
#
# The names are LibreOffice's own, so a document gets the look the user gave it. These
# definitions are close to LibreOffice's defaults, and only for a document without the style.

_BODY_STYLE = "Text_20_body"
_BULLET_LIST = "List_20_1"
_NUMBERED_LIST = "Numbering_20_123"
_BULLETS = "•◦▪"
_LIST_LEVELS = 10

_BOLD = 'fo:font-weight="bold" style:font-weight-asian="bold" style:font-weight-complex="bold"'
_ITALIC = 'fo:font-style="italic" style:font-style-asian="italic" style:font-style-complex="italic"'
_CODE_FONT = (
    'fo:font-family="\'Liberation Mono\'" style:font-family-generic="modern" '
    'style:font-pitch="fixed"'
)
_HEADING_FONT = 'fo:font-family="\'Liberation Sans\'" style:font-family-generic="swiss"'
_HEADING_SIZES = {1: 18, 2: 16, 3: 14, 4: 13, 5: 12, 6: 11}

_FORMATS = {
    "strong": _BOLD,
    "em": _ITALIC,
    "s": 'style:text-line-through-style="solid" style:text-line-through-type="single"',
}
_ALIGNMENTS = {"left": "start", "center": "center", "right": "end"}

_STYLE_NAME = odf_name("text:style-name")
_PARENT_STYLE = odf_name("style:parent-style-name")
_LIST_ITEM = odf_name("text:list-item")


def _paragraph_style(
    name: str, parent: str, paragraph: str = "", text: str = "", *, attributes: str = ""
) -> str:
    return (
        f'<style:style style:name="{name}" style:display-name="{name.replace("_20_", " ")}" '
        f'style:family="paragraph" style:parent-style-name="{parent}" {attributes}>'
        f"<style:paragraph-properties {paragraph}/><style:text-properties {text}/></style:style>"
    )


def _heading_style(level: int, size: int) -> str:
    return _paragraph_style(
        f"Heading_20_{level}",
        "Heading",
        text=f'{_BOLD} fo:font-size="{size}pt" style:font-size-asian="{size}pt" '
        f'style:font-size-complex="{size}pt"',
        attributes=f'style:default-outline-level="{level}"',
    )


def _list_style(name: str, *, is_numbered: bool) -> str:
    levels = []
    for level in range(1, _LIST_LEVELS + 1):
        kind, mark = "bullet", f'text:bullet-char="{_BULLETS[(level - 1) % len(_BULLETS)]}"'
        if is_numbered:
            kind, mark = "number", 'style:num-format="1" style:num-suffix="."'
        indent = f"{level * 0.635 + 0.635:.3f}cm"
        levels.append(
            f'<text:list-level-style-{kind} text:level="{level}" {mark}>'
            '<style:list-level-properties text:list-level-position-and-space-mode="label-alignment">'
            '<style:list-level-label-alignment text:label-followed-by="listtab" '
            f'text:list-tab-stop-position="{indent}" fo:margin-left="{indent}" '
            'fo:text-indent="-0.635cm"/></style:list-level-properties>'
            f"</text:list-level-style-{kind}>"
        )
    return (
        f'<text:list-style style:name="{name}" style:display-name="{name.replace("_20_", " ")}">'
        f"{''.join(levels)}</text:list-style>"
    )


_STYLES = {
    ("paragraph", "Standard"): '<style:style style:name="Standard" style:family="paragraph"/>',
    ("paragraph", _BODY_STYLE): _paragraph_style(
        _BODY_STYLE, "Standard", 'fo:margin-bottom="0.247cm" fo:line-height="115%"'
    ),
    ("paragraph", "List"): _paragraph_style("List", _BODY_STYLE, 'fo:margin-bottom="0.1cm"'),
    ("paragraph", "Quotations"): _paragraph_style(
        "Quotations",
        "Standard",
        'fo:margin-left="1cm" fo:margin-right="1cm" fo:margin-bottom="0.499cm"',
    ),
    ("paragraph", "Preformatted_20_Text"): _paragraph_style(
        "Preformatted_20_Text",
        "Standard",
        'fo:margin-bottom="0.247cm"',
        f'{_CODE_FONT} fo:font-size="10pt"',
    ),
    ("paragraph", "Table_20_Contents"): _paragraph_style(
        "Table_20_Contents", "Standard", 'fo:margin-top="0cm" fo:margin-bottom="0cm"'
    ),
    ("paragraph", "Table_20_Heading"): _paragraph_style(
        "Table_20_Heading", "Table_20_Contents", text=_BOLD
    ),
    ("paragraph", "Heading"): _paragraph_style(
        "Heading",
        "Standard",
        'fo:margin-top="0.423cm" fo:margin-bottom="0.212cm" fo:keep-with-next="always"',
        _HEADING_FONT,
    ),
    **{
        ("paragraph", f"Heading_20_{level}"): _heading_style(level, size)
        for level, size in _HEADING_SIZES.items()
    },
    ("text", "Source_20_Text"): (
        '<style:style style:name="Source_20_Text" style:display-name="Source Text" '
        f'style:family="text"><style:text-properties {_CODE_FONT}/></style:style>'
    ),
    ("text", "Internet_20_link"): (
        '<style:style style:name="Internet_20_link" style:display-name="Internet link" '
        'style:family="text"><style:text-properties fo:color="#000080" '
        'style:text-underline-style="solid" style:text-underline-width="auto" '
        'style:text-underline-color="font-color"/></style:style>'
    ),
    ("list", _BULLET_LIST): _list_style(_BULLET_LIST, is_numbered=False),
    ("list", _NUMBERED_LIST): _list_style(_NUMBERED_LIST, is_numbered=True),
}


# ---- content ----


@dataclass
class _List:
    is_numbered: bool
    items: int = 0
    is_item_due: bool = False
    # The list and its open item in the document. None until something is written into them.
    element: object = None
    item: object = None


def _add(parent, name: str, **attributes: str):
    """Add an element at the end of another; `style_name` stands for the prefix's own one."""
    prefix = name.partition(":")[0]
    child = parent.makeelement(odf_name(name))
    for attribute, value in attributes.items():
        child.set(odf_name(f"{prefix}:{attribute.replace('_', '-')}"), value)
    parent.append(child)
    return child


class _MarkdownWriter:
    """Adds parsed Markdown to the end of a document, with the styles the document has."""

    def __init__(self, package: Package, body_style: str):
        self._package = package
        self._body_style = body_style
        self._lists: list[_List] = []
        self._quote_depth = 0

    def write(self, parsed: list) -> None:
        tokens = iter(parsed)
        paragraph = None
        for token in tokens:
            match token.type:
                case "paragraph_open":
                    paragraph = self._add_text_paragraph()
                case "heading_open":
                    level = token.tag[1]
                    paragraph = self._add_paragraph(f"Heading_20_{level}", outline_level=level)
                case "inline":
                    self._add_inline(paragraph, token.children)
                case "fence" | "code_block":
                    code = self._add_paragraph("Preformatted_20_Text")
                    store_text([TextPiece(code, "text")], [[token.content.rstrip("\n")]])
                case "hr":
                    self._add_page_break()
                case "blockquote_open":
                    self._quote_depth += 1
                case "blockquote_close":
                    self._quote_depth -= 1
                case "bullet_list_open" | "ordered_list_open":
                    self._lists.append(_List(is_numbered=token.type == "ordered_list_open"))
                case "bullet_list_close" | "ordered_list_close":
                    self._lists.pop()
                case "list_item_open":
                    self._lists[-1].items += 1
                    self._lists[-1].item = None
                    self._lists[-1].is_item_due = True
                case "list_item_close":
                    if self._lists[-1].is_item_due:
                        self._add_text_paragraph()
                case "table_open":
                    self._add_table(tokens)
        self._package.mark_changed(self._package.body)

    def _style(self, family: str, name: str) -> str:
        return self._package.require_style(family, name, _STYLES)

    def _container(self):
        """Return the element that takes the next paragraph: the open list item or the body."""
        container = self._package.body
        for current in self._lists:
            if current.element is None:
                style = _NUMBERED_LIST if current.is_numbered else _BULLET_LIST
                current.element = _add(
                    container, "text:list", style_name=self._style("list", style)
                )
            if current.item is None and current.is_item_due:
                is_first = current.element.find(_LIST_ITEM) is None
                current.item = _add(current.element, "text:list-item")
                if current.is_numbered and is_first:
                    # After a table the list is a new one, but its numbers go on.
                    current.item.set(odf_name("text:start-value"), str(current.items))
                current.is_item_due = False
            elif current.item is None:
                # The rest of an item, behind a table: it has no number of its own.
                current.item = _add(current.element, "text:list-header")
            container = current.item
        return container

    def _add_paragraph(self, style: str, *, outline_level: str = ""):
        style = self._style("paragraph", style)
        if outline_level:
            return _add(self._container(), "text:h", style_name=style, outline_level=outline_level)
        return _add(self._container(), "text:p", style_name=style)

    def _add_text_paragraph(self):
        if self._quote_depth:
            return self._add_paragraph("Quotations")
        return self._add_paragraph("List" if self._lists else self._body_style)

    def _add_page_break(self) -> None:
        # Behind an empty paragraph, because what follows can be a list or a table.
        style = self._package.automatic_style(
            "paragraph",
            '<style:paragraph-properties fo:break-after="page"/>',
            parent=self._style("paragraph", "Standard"),
        )
        _add(self._container(), "text:p", style_name=style)

    def _add_table(self, tokens: Iterator) -> None:
        rows = table_rows(tokens)
        # LibreOffice drops a table inside a list. So the list ends here and goes on below it.
        for current in self._lists:
            current.element = current.item = None

        table_style = self._package.automatic_style(
            "table", '<style:table-properties table:align="margins" fo:margin-bottom="0.247cm"/>'
        )
        cell_style = self._package.automatic_style(
            "table-cell",
            '<style:table-cell-properties fo:border="0.5pt solid #000000" fo:padding="0.1cm"/>',
        )
        table = _add(self._package.body, "table:table", style_name=table_style)
        _add(table, "table:table-column", number_columns_repeated=str(len(rows[0])))
        header = _add(table, "table:table-header-rows")
        for row_index, cells in enumerate(rows):
            row = _add(table if row_index else header, "table:table-row")
            text_style = self._style(
                "paragraph", "Table_20_Contents" if row_index else "Table_20_Heading"
            )
            for children, alignment in cells:
                cell = _add(row, "table:table-cell", style_name=cell_style)
                cell.set(odf_name("office:value-type"), "string")
                style = text_style
                if alignment:
                    style = self._package.automatic_style(
                        "paragraph",
                        f'<style:paragraph-properties fo:text-align="{_ALIGNMENTS[alignment]}"/>',
                        parent=text_style,
                    )
                self._add_inline(_add(cell, "text:p", style_name=style), children)

    def _add_inline(self, paragraph, tokens: list) -> None:
        pieces = []
        contents = []
        for address, linked in groupby(inline_texts(tokens), key=lambda piece: piece.address):
            parent = paragraph if address is None else self._add_link(paragraph, address)
            for formats, texts in groupby(linked, key=lambda piece: piece.formats):
                if formats:
                    span = _add(parent, "text:span", style_name=self._text_style(formats))
                    pieces.append(TextPiece(span, "text"))
                elif len(parent):
                    pieces.append(TextPiece(parent[-1], "tail"))
                else:
                    pieces.append(TextPiece(parent, "text"))
                contents.append(["".join(piece.text for piece in texts)])
        store_text(pieces, contents)

    def _text_style(self, formats: frozenset[str]) -> str:
        properties = " ".join(_FORMATS[name] for name in sorted(formats - {"code"}))
        return self._package.automatic_style(
            "text",
            f"<style:text-properties {properties}/>",
            parent=self._style("text", "Source_20_Text") if "code" in formats else None,
        )

    def _add_link(self, paragraph, address: str):
        style = self._style("text", "Internet_20_link")
        link = _add(paragraph, "text:a", style_name=style, visited_style_name=style)
        link.set(odf_name("xlink:type"), "simple")
        link.set(odf_name("xlink:href"), address)
        return link


def _new_document(path: str) -> Package:
    package = Package(path)
    styles = package.root("styles.xml")
    styles.find(odf_name("office:automatic-styles")).append(
        odf_element(
            '<style:page-layout style:name="Page"><style:page-layout-properties '
            'fo:page-width="21cm" fo:page-height="29.7cm" fo:margin="2cm"/></style:page-layout>'
        )
    )
    styles.find(odf_name("office:master-styles")).append(
        odf_element('<style:master-page style:name="Standard" style:page-layout-name="Page"/>')
    )
    package.mark_changed(styles)
    now = datetime.now(UTC).replace(tzinfo=None).isoformat(timespec="seconds")
    package.add_part(
        "meta.xml",
        odf_element(
            '<office:document-meta office:version="1.3"><office:meta>'
            f"<meta:initial-creator>{_AUTHOR}</meta:initial-creator>"
            f"<meta:creation-date>{now}</meta:creation-date></office:meta></office:document-meta>"
        ),
    )
    return package


def _body_style_of(package: Package) -> str:
    """Return the style the paragraphs of a document use most likely: LibreOffice has two."""
    document = package.body.getroottree()
    names = {element.get(_STYLE_NAME) for element in document.iter(odf_name("text:p"))}
    names.update(style.get(_PARENT_STYLE) for style in document.iter(odf_name("style:style")))
    return _BODY_STYLE if _BODY_STYLE in names else "Standard"


@office_tool
def main(file_path: str, content: str, mode: str = "create") -> str:
    check_extension(file_path, ".odt")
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
    if mode == "append":
        package = open_package(storage, file_path)
        body_style = _body_style_of(package)
    else:
        package = _new_document(file_path)
        body_style = _BODY_STYLE
    _MarkdownWriter(package, body_style).write(parse_markdown(content))
    save_package(storage, file_path, package)

    if mode == "append":
        return f"Added the content to the end of '{file_path}'."
    return f"Wrote a new Writer document to '{file_path}'."
