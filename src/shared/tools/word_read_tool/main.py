import re
from collections.abc import Iterator
from itertools import groupby

from epicstaff_common.office import (
    MAX_CONTENT_CHARACTERS,
    OfficeStorage,
    OfficeToolError,
    check_extension,
    headers_and_footers,
    office_tool,
    open_document,
    paragraph_text,
    paragraphs,
    text_pieces,
    word_tag,
)

_PARAGRAPH = word_tag("p")
_TABLE = word_tag("tbl")
_VALUE = word_tag("val")
# Content controls and custom XML wrap blocks, rows and cells without being content themselves.
_WRAPPERS = frozenset(map(word_tag, ("sdt", "sdtContent", "customXml")))
_MAX_QUOTE_CHARACTERS = 200
_MAX_OPEN_COMMENTS = 100


def _children(element, *tags: str) -> Iterator:
    """Yield the children with one of `tags`, also from inside content controls."""
    for child in element:
        if child.tag in tags:
            yield child
        elif child.tag in _WRAPPERS:
            yield from _children(child, *tags)


class _Formats:
    """Finds the heading level and the list format of a paragraph, from it or its styles."""

    def __init__(self, document):
        self._styles = {}
        self._default_style_id = None
        for style in document.styles.element.iterchildren(word_tag("style")):
            style_id = style.get(word_tag("styleId"))
            self._styles[style_id] = style
            is_default = style.get(word_tag("default")) in ("1", "true", "on")
            if is_default and style.get(word_tag("type")) == "paragraph":
                self._default_style_id = style_id
        self._list_formats = self._read_list_formats(document)

    @staticmethod
    def _read_list_formats(document) -> dict[tuple[str, str], str]:
        """Map (list number, level) to the number format, such as `bullet` or `decimal`."""
        from docx.opc.constants import RELATIONSHIP_TYPE

        root = next(
            (
                relationship.target_part.element
                for relationship in document.part.rels.values()
                if relationship.reltype == RELATIONSHIP_TYPE.NUMBERING
            ),
            None,
        )
        if root is None:
            return {}
        levels = {}
        for definition in root.iterchildren(word_tag("abstractNum")):
            levels[definition.get(word_tag("abstractNumId"))] = {
                level.get(word_tag("ilvl")): _value(level, "numFmt")
                for level in definition.iterchildren(word_tag("lvl"))
            }
        return {
            (number.get(word_tag("numId")), level): number_format
            for number in root.iterchildren(word_tag("num"))
            for level, number_format in levels.get(_value(number, "abstractNumId"), {}).items()
        }

    def _properties(self, paragraph) -> Iterator:
        """Yield the paragraph's own properties, then those of its style and base styles."""
        own = paragraph.find(_PARAGRAPH_PROPERTIES)
        if own is not None:
            yield own
        style_id = _value(own, "pStyle") or self._default_style_id
        seen = set()
        while style_id in self._styles and style_id not in seen:
            seen.add(style_id)
            style = self._styles[style_id]
            properties = style.find(_PARAGRAPH_PROPERTIES)
            if properties is not None:
                yield properties
            style_id = _value(style, "basedOn")

    def prefix(self, paragraph) -> str:
        """Return the Markdown mark the paragraph starts with, or an empty string."""
        outline_level = number_id = list_level = None
        for properties in self._properties(paragraph):
            outline_level = outline_level or _value(properties, "outlineLvl")
            numbering = properties.find(word_tag("numPr"))
            number_id = number_id or _value(numbering, "numId")
            list_level = list_level or _value(numbering, "ilvl")

        # Level 9 means body text.
        if outline_level in set("012345678"):
            return "#" * min(int(outline_level) + 1, 6) + " "
        list_level = list_level or "0"
        number_format = self._list_formats.get((number_id, list_level))
        if number_format in (None, "none"):
            return ""
        return "  " * int(list_level) + ("- " if number_format == "bullet" else "1. ")


_PARAGRAPH_PROPERTIES = word_tag("pPr")


def _value(element, child_name: str) -> str | None:
    child = None if element is None else element.find(word_tag(child_name))
    return None if child is None else child.get(_VALUE)


def _markdown_text(paragraph, document) -> str:
    """Return the paragraph's text with its web links as `[text](url)`."""
    from docx.oxml.ns import qn

    def link_of(piece):
        return next(piece[0].iterancestors(word_tag("hyperlink")), None)

    parts = []
    for link, pieces in groupby(text_pieces(paragraph), key=link_of):
        text = "".join(piece_text for _, piece_text in pieces)
        relationship_id = None if link is None else link.get(qn("r:id"))
        if text.strip() and relationship_id in document.part.rels:
            text = f"[{text}]({document.part.rels[relationship_id].target_ref})"
        parts.append(text)
    return "".join(parts)


def _table_markdown(table, document) -> str:
    rows = []
    for row in _children(table, word_tag("tr")):
        cells = []
        for cell in _children(row, word_tag("tc")):
            texts = (_markdown_text(paragraph, document) for paragraph in paragraphs(cell))
            text = "<br>".join(text.strip() for text in texts if text.strip())
            cells.append(text.replace("|", r"\|").replace("\n", "<br>"))
            span = _value(cell.find(word_tag("tcPr")), "gridSpan") or "1"
            # Word tables have at most 63 columns, whatever the file claims.
            cells += [""] * (min(int(span), 63) - 1)
        rows.append(cells)
    if not any(any(cells) for cells in rows):
        return ""
    width = max(map(len, rows))
    lines = [f"| {' | '.join(cells + [''] * (width - len(cells)))} |" for cells in rows]
    return "\n".join([lines[0], "|" + " --- |" * width, *lines[1:]])


def _blocks(document) -> list[str]:
    formats = _Formats(document)
    blocks = []
    for element in _children(document.element.body, _PARAGRAPH, _TABLE):
        if element.tag == _TABLE:
            block = _table_markdown(element, document)
        else:
            block = _markdown_text(element, document)
            if block.strip():
                block = formats.prefix(element) + block
        if block.strip():
            blocks.append(block)
    return blocks


def _commented_texts(document) -> dict[str, str]:
    """Map each comment id to the start of the text it is attached to."""
    start, end, text = word_tag("commentRangeStart"), word_tag("commentRangeEnd"), word_tag("t")
    quotes = {}
    open_ids = set()
    for element in document.element.body.iter(start, end, _PARAGRAPH, text):
        comment_id = element.get(word_tag("id"))
        if element.tag == start:
            # Each open comment gets a copy of the text that follows, so many of them are slow.
            if len(open_ids) < _MAX_OPEN_COMMENTS:
                open_ids.add(comment_id)
                quotes[comment_id] = ""
        elif element.tag == end:
            open_ids.discard(comment_id)
        else:
            addition = " " if element.tag == _PARAGRAPH else element.text or ""
            for open_id in open_ids:
                if len(quotes[open_id]) <= _MAX_QUOTE_CHARACTERS:
                    quotes[open_id] += addition
    return {comment_id: _one_line(quote) for comment_id, quote in quotes.items()}


def _one_line(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _after_the_body(document) -> str:
    lines = [
        text
        for root in headers_and_footers(document)
        for paragraph in paragraphs(root)
        if (text := _one_line(paragraph_text(paragraph)))
    ]
    if lines:
        lines.insert(0, "\nHeaders and footers:")

    quotes = _commented_texts(document)
    comments = []
    for comment in document.comments:
        quote = quotes.get(str(comment.comment_id), "")
        if len(quote) > _MAX_QUOTE_CHARACTERS:
            quote = quote[:_MAX_QUOTE_CHARACTERS] + "..."
        place = f' on "{quote}"' if quote else ""
        comments.append(f"- {comment.author}{place}: {_one_line(comment.text)}")
    if comments:
        lines += ["\nComments:", *comments]
    return "\n".join(lines)


def _page(blocks: list[str], offset: int, limit: int) -> tuple[list[str], int, list[str]]:
    """Return the shown blocks, the number of the last one, and notices about what is cut."""
    shown = []
    notices = []
    free_characters = MAX_CONTENT_CHARACTERS
    number = offset - 1
    for block in blocks[offset - 1 : offset - 1 + limit]:
        text = f"[{number + 1}] {block}"
        if len(text) + 1 > free_characters:
            if shown:
                break
            text = text[: free_characters - 1]
            notices.append(f"Block {offset} is too long to show whole and was cut.")
        shown.append(text)
        free_characters -= len(text) + 1
        number += 1
    return shown, number, notices


@office_tool
def main(file_path: str, offset: int = 1, limit: int = 200) -> str:
    check_extension(file_path, ".docx")
    for name, value in (("offset", offset), ("limit", limit)):
        if value < 1:
            raise OfficeToolError(f"{name} must be >= 1, got {value}.")

    document = open_document(OfficeStorage(), file_path)
    blocks = _blocks(document)
    if blocks and offset > len(blocks):
        raise OfficeToolError(
            f"offset {offset} is out of range: '{file_path}' has {len(blocks)} blocks."
        )

    shown, last, notices = _page(blocks, offset, limit) if blocks else ([], 0, [])
    if not blocks:
        shown.append(f"'{file_path}' has no text in its body.")
    if last < len(blocks):
        notices.append(
            f"Showing blocks {offset}-{last} of {len(blocks)}. Pass offset={last + 1} to read on."
        )
    else:
        extra = _after_the_body(document)
        free_characters = max(MAX_CONTENT_CHARACTERS - sum(len(text) + 1 for text in shown), 0)
        if len(extra) > free_characters:
            extra = extra[:free_characters]
            notices.append("The headers, footers and comments did not fit and were cut.")
            if offset < last:
                notices.append(f"Pass offset={last} to see more of them.")
        if extra:
            shown.append(extra)
    if notices:
        shown.append("\n" + " ".join(notices))
    return "\n".join(shown)
