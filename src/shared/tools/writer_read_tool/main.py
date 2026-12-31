from collections.abc import Iterator
from itertools import groupby

from epicstaff_common.office import (
    OfficeStorage,
    OfficeToolError,
    check_extension,
    numbered_blocks,
    office_tool,
    one_line,
)
from epicstaff_common.opendocument import (
    COMMENT,
    COMMENT_END,
    COMMENT_NAME,
    COVERED_CELL,
    INDEX_TAGS,
    NOTE,
    PARAGRAPH_TAGS,
    TABLE_CELL,
    Package,
    headers_and_footers,
    odf_name,
    open_package,
    paragraph_text,
    paragraphs,
    text_pieces,
)

_LIST = odf_name("text:list")
_LIST_ITEM = odf_name("text:list-item")
_LIST_STYLE = odf_name("text:list-style")
_TABLE = odf_name("table:table")
_ROW = odf_name("table:table-row")
_ROW_GROUPS = tuple(
    map(odf_name, ("table:table-header-rows", "table:table-rows", "table:table-row-group"))
)
# These wrap paragraphs and tables without being content themselves.
_WRAPPERS = (
    *INDEX_TAGS,
    *map(
        odf_name,
        ("text:section", "text:index-body", "text:index-title", "text:numbered-paragraph"),
    ),
)
_MAX_QUOTE_CHARACTERS = 200
_MAX_OPEN_COMMENTS = 100


def _list_marks(package: Package) -> dict[tuple[str, str], str]:
    """Map (list style, level) to the Markdown mark of its items."""
    marks = {}
    # A list style of the text itself goes before one with the same name in styles.xml.
    for part in ("styles.xml", "content.xml"):
        root = package.root(part)
        for style in () if root is None else root.iter(_LIST_STYLE):
            for level in style.iterchildren("{*}*"):
                if level.tag != odf_name("text:list-level-style-number"):
                    mark = "- "
                else:
                    mark = "1. " if level.get(odf_name("style:num-format")) else ""
                marks[style.get(odf_name("style:name")), level.get(odf_name("text:level"))] = mark
    return marks


class _BodyReader:
    """Collects the paragraphs and tables of a document as Markdown blocks."""

    def __init__(self, package: Package):
        self.blocks: list[str] = []
        self._list_marks = _list_marks(package)
        self._read(package.body)

    def _read(self, container, *, level: int = 0, list_style: str = "", mark: str = "") -> None:
        """Read the children of a container; the first paragraph gets the mark of a list item."""
        for element in container:
            if element.tag in PARAGRAPH_TAGS:
                text = _markdown_text(element)
                if text.strip():
                    self.blocks.append((_heading_mark(element) or mark) + text)
                    mark = ""
            elif element.tag == _TABLE:
                table = _table_markdown(element)
                if table:
                    self.blocks.append(table)
            elif element.tag == _LIST:
                self._read_list(element, level + 1, list_style)
            elif element.tag in _WRAPPERS:
                self._read(element, level=level, list_style=list_style)

    def _read_list(self, element, level: int, outer_style: str) -> None:
        style = element.get(odf_name("text:style-name")) or outer_style
        mark = self._list_marks.get((style, str(level)), "- ")
        if mark:
            mark = "  " * (level - 1) + mark
        for item in element:
            # The other kind of child is a list header, which has no bullet or number.
            item_mark = mark if item.tag == _LIST_ITEM else ""
            self._read(item, level=level, list_style=style, mark=item_mark)


def _heading_mark(paragraph) -> str:
    if paragraph.tag != odf_name("text:h"):
        return ""
    level = paragraph.get(odf_name("text:outline-level"), "1")
    return "#" * (min(int(level), 6) if level.isdecimal() else 1) + " "


def _markdown_text(paragraph) -> str:
    """Return the paragraph's text with its web links as `[text](url)`."""
    parts = []
    for link, pieces in groupby(text_pieces(paragraph), key=lambda piece: piece.link):
        text = "".join(piece.text for piece in pieces)
        address = "" if link is None else link.get(odf_name("xlink:href"), "")
        # "#..." leads to a place in the same document; a table of contents is full of them.
        if text.strip() and address and not address.startswith("#"):
            text = f"[{text}]({address})"
        parts.append(text)
    return "".join(parts)


def _rows(table) -> Iterator:
    for child in table:
        if child.tag == _ROW:
            yield child
        elif child.tag in _ROW_GROUPS:
            yield from _rows(child)


def _table_markdown(table) -> str:
    rows = []
    for row in _rows(table):
        cells = []
        for cell in row.iterchildren(TABLE_CELL, COVERED_CELL):
            texts = map(_markdown_text, paragraphs(cell))
            text = "<br>".join(text.strip() for text in texts if text.strip())
            cells.append(text.replace("|", r"\|").replace("\n", "<br>"))
        rows.append(cells)
    if not any(any(cells) for cells in rows):
        return ""
    width = max(map(len, rows))
    lines = [f"| {' | '.join(cells + [''] * (width - len(cells)))} |" for cells in rows]
    return "\n".join([lines[0], "|" + " --- |" * width, *lines[1:]])


def _commented_texts(body) -> dict[str, str]:
    """Map the name of each comment that has a range to the start of the text in it."""
    names = {end.get(COMMENT_NAME) for end in body.iter(COMMENT_END)}
    quotes = {}
    open_names = set()
    for paragraph in paragraphs(body) if names else ():
        for piece in text_pieces(paragraph):
            # A piece stands behind the element before it, so behind the mark of a comment.
            if piece.place == "tail" and piece.anchor.tag in (COMMENT, COMMENT_END):
                name = piece.anchor.get(COMMENT_NAME)
                if piece.anchor.tag == COMMENT_END:
                    open_names.discard(name)
                # Each open comment gets a copy of the text that follows, so many are slow.
                elif name in names and len(open_names) < _MAX_OPEN_COMMENTS:
                    open_names.add(name)
                    quotes[name] = ""
            _add_text(quotes, open_names, piece.text)
        _add_text(quotes, open_names, " ")
    return {name: one_line(quote) for name, quote in quotes.items()}


def _add_text(quotes: dict[str, str], open_names: set[str], text: str) -> None:
    for name in open_names:
        if len(quotes[name]) <= _MAX_QUOTE_CHARACTERS:
            quotes[name] += text


def _text_inside(element) -> str:
    """Return the text of a note or a comment on one line."""
    return one_line(" ".join(map(paragraph_text, element.iter(*PARAGRAPH_TAGS))))


def _is_deleted(element) -> bool:
    return next(element.iterancestors(odf_name("text:tracked-changes")), None) is not None


def _after_the_body(package: Package) -> str:
    lines = [
        text
        for area in headers_and_footers(package)
        for paragraph in paragraphs(area)
        if (text := one_line(paragraph_text(paragraph)))
    ]
    if lines:
        lines.insert(0, "\nHeaders and footers:")

    notes = [
        f"- [{note.findtext(odf_name('text:note-citation'), '')}] {_text_inside(note)}"
        for note in package.body.iter(NOTE)
        if not _is_deleted(note)
    ]
    if notes:
        lines += ["\nFootnotes and endnotes:", *notes]

    quotes = _commented_texts(package.body)
    comments = []
    for comment in package.body.iter(COMMENT):
        if _is_deleted(comment):
            continue
        quote = quotes.get(comment.get(COMMENT_NAME), "")
        if len(quote) > _MAX_QUOTE_CHARACTERS:
            quote = quote[:_MAX_QUOTE_CHARACTERS] + "..."
        place = f' on "{quote}"' if quote else ""
        author = comment.findtext(odf_name("dc:creator"), "")
        comments.append(f"- {author}{place}: {_text_inside(comment)}")
    if comments:
        lines += ["\nComments:", *comments]
    return "\n".join(lines)


@office_tool
def main(file_path: str, offset: int = 1, limit: int = 200) -> str:
    check_extension(file_path, ".odt")
    for name, value in (("offset", offset), ("limit", limit)):
        if value < 1:
            raise OfficeToolError(f"{name} must be >= 1, got {value}.")

    package = open_package(OfficeStorage(), file_path, for_reading=True)
    return numbered_blocks(
        _BodyReader(package).blocks,
        lambda: _after_the_body(package),
        path=file_path,
        offset=offset,
        limit=limit,
    )
