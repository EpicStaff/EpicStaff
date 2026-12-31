"""What the built-in LibreOffice tools share: the OpenDocument file itself, and the text of a
Writer document.

lxml is imported inside the functions that need it: this package is installed into every
sandbox environment, and most of those don't have it.
"""

import io
import posixpath
import re
import zipfile
from collections.abc import Iterable, Iterator
from copy import copy
from dataclasses import dataclass, field
from functools import cached_property
from itertools import count

from epicstaff_common.office import (
    Edit,
    OfficeStorage,
    OfficeToolError,
    edit_pieces,
    find_matches,
    opening,
    remove_element,
)

_OASIS = "urn:oasis:names:tc:opendocument:xmlns"
_NAMESPACES = {
    "office": f"{_OASIS}:office:1.0",
    "text": f"{_OASIS}:text:1.0",
    "table": f"{_OASIS}:table:1.0",
    "style": f"{_OASIS}:style:1.0",
    "number": f"{_OASIS}:datastyle:1.0",
    "fo": f"{_OASIS}:xsl-fo-compatible:1.0",
    "svg": f"{_OASIS}:svg-compatible:1.0",
    "draw": f"{_OASIS}:drawing:1.0",
    "meta": f"{_OASIS}:meta:1.0",
    "config": f"{_OASIS}:config:1.0",
    "manifest": f"{_OASIS}:manifest:1.0",
    "dc": "http://purl.org/dc/elements/1.1/",
    "xlink": "http://www.w3.org/1999/xlink",
    "loext": "urn:org:documentfoundation:names:experimental:office:xmlns:loext:1.0",
    "calcext": "urn:org:documentfoundation:names:experimental:calc:xmlns:calcext:1.0",
    "of": f"{_OASIS}:of:1.2",
}


def odf_name(name: str) -> str:
    """Turn `text:p` into the name lxml uses, with the whole namespace in front."""
    prefix, _, local_name = name.partition(":")
    return f"{{{_NAMESPACES[prefix]}}}{local_name}"


def _odf_names(*names: str) -> tuple[str, ...]:
    return tuple(map(odf_name, names))


def odf_element(markup: str):
    """Parse one element that is written without its namespace declarations."""
    from lxml import etree

    declarations = " ".join(f'xmlns:{prefix}="{uri}"' for prefix, uri in _NAMESPACES.items())
    element = etree.fromstring(re.sub(r"^<[\w:-]+", rf"\g<0> {declarations}", markup))
    etree.cleanup_namespaces(element)
    return element


# ---- the file ----

CONTENT = "content.xml"
STYLES = "styles.xml"
_MANIFEST = "META-INF/manifest.xml"
_SIGNATURES = "META-INF/documentsignatures.xml"

# What a file of each kind is called, in its media type and as the element with its content.
_KINDS = {".odt": "text", ".ods": "spreadsheet"}
_MAX_SPACES = 100_000

_NEW_PARTS = {
    CONTENT: '<office:document-content office:version="1.3"><office:automatic-styles/>'
    "<office:body><office:{kind}/></office:body></office:document-content>",
    STYLES: '<office:document-styles office:version="1.3"><office:styles/>'
    "<office:automatic-styles/><office:master-styles/></office:document-styles>",
    _MANIFEST: '<manifest:manifest manifest:version="1.3">'
    '<manifest:file-entry manifest:full-path="/" manifest:version="1.3" '
    'manifest:media-type="{media_type}"/>'
    '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>'
    '<manifest:file-entry manifest:full-path="styles.xml" manifest:media-type="text/xml"/>'
    "</manifest:manifest>",
}

_STYLE_NAME = odf_name("style:name")
_PARENT_STYLE = odf_name("style:parent-style-name")
_LIST_STYLE = odf_name("text:list-style")


def _parse(content: bytes):
    """Parse an XML part that `OfficeStorage` has checked for its size and for entities.

    The parser's own limits stay on: nesting over 256 levels would be too deep for the tools.
    """
    from lxml import etree

    # collect_ids: with it, a file that uses one xml:id twice can't be parsed.
    parser = etree.XMLParser(resolve_entities=False, no_network=True, collect_ids=False)
    root = etree.fromstring(content, parser)
    for spaces in root.iter(_SPACES):
        if int(spaces.get(_COUNT, "1")) > _MAX_SPACES:
            raise ValueError("too many spaces in one element")
    return root


class Package:
    """An OpenDocument file: a zip of parts, of which only the changed ones are written anew."""

    def __init__(self, path: str, content: bytes | None = None) -> None:
        """Open a file, or start a new one when there is no content.

        A password-protected file fails here or on its first part: it has no readable XML.
        """
        self.path = path
        self._kind = _KINDS[posixpath.splitext(path)[1].lower()]
        self._media_type = f"application/vnd.oasis.opendocument.{self._kind}"
        self._roots: dict[str, object] = {}
        self._changed: set[str] = set()
        # The automatic styles made here: (family, properties, parent) -> name.
        self._added_styles: dict[tuple[str, str, str | None], str] = {}
        self._style_numbers = count(1)
        with opening(path):
            self._archive = zipfile.ZipFile(io.BytesIO(content or self._new_file()))
            if self._stored_media_type() != self._media_type:
                raise ValueError("another kind of file")

    def _new_file(self) -> bytes:
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, markup in _NEW_PARTS.items():
                markup = markup.format(kind=self._kind, media_type=self._media_type)
                archive.writestr(name, _xml_bytes(odf_element(markup)))
        return output.getvalue()

    def _stored_media_type(self) -> str | None:
        if "mimetype" in self._archive.namelist():
            return self._archive.read("mimetype").decode().strip()
        for entry in self.root(_MANIFEST).iter(odf_name("manifest:file-entry")):
            if entry.get(odf_name("manifest:full-path")) == "/":
                return entry.get(odf_name("manifest:media-type"))
        return None

    @property
    def is_signed(self) -> bool:
        return _SIGNATURES in self._archive.namelist()

    def root(self, name: str):
        """Return the root element of an XML part, or None when the file doesn't have it."""
        if name not in self._roots:
            if name not in self._archive.namelist():
                return None
            with opening(self.path):
                self._roots[name] = _parse(self._archive.read(name))
        return self._roots[name]

    def open_content(self):
        """Open the content for a tool that streams it instead of loading it."""
        return self._archive.open(CONTENT)

    def declare_namespaces(self) -> None:
        """Declare the prefix `of:`, which stored formulas start with, when the content lacks it.

        Call this before anything keeps an element of the content: it is parsed again. lxml can't
        add a declaration to an element, and moving the children to a new root takes minutes.
        """
        from lxml import etree

        root = self.root(CONTENT)
        if "of" not in root.nsmap:
            declarations = " ".join(
                f'xmlns:{prefix}="{uri}"'
                for prefix, uri in _NAMESPACES.items()
                if prefix not in root.nsmap
            )
            markup = etree.tostring(root, encoding="unicode", with_tail=False)
            markup = re.sub(r"^<[^\s/>]+", rf"\g<0> {declarations}", markup)
            self._roots[CONTENT] = _parse(markup.encode())

    @cached_property
    def body(self):
        """The element that holds the text or the sheets."""
        with opening(self.path):
            body = self.root(CONTENT).find(f"office:body/office:{self._kind}", _NAMESPACES)
            if body is None:
                raise ValueError("the content is of another kind")
        return body

    def mark_changed(self, element) -> None:
        """Have the part that `element` is in written with its changes."""
        root = element.getroottree().getroot()
        self._changed.update(name for name, part in self._roots.items() if part is root)

    def add_part(self, name: str, root) -> None:
        """Add an XML part that the file doesn't have, and list it in the manifest."""
        self._roots[name] = root
        self._changed.add(name)
        manifest = self.root(_MANIFEST)
        if manifest is not None:
            entry = odf_element('<manifest:file-entry manifest:media-type="text/xml"/>')
            entry.set(odf_name("manifest:full-path"), name)
            manifest.append(entry)
            self.mark_changed(manifest)

    def to_bytes(self) -> bytes:
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
            # Other programs tell the kind of file by these bytes, at this place.
            target.writestr("mimetype", self._media_type, zipfile.ZIP_STORED)
            for entry in self._archive.infolist():
                name = entry.filename
                if name in self._changed:
                    target.writestr(copy(entry), _xml_bytes(self._roots[name]))
                elif name != "mimetype":
                    target.writestr(copy(entry), self._archive.read(entry))
            for name in sorted(self._changed.difference(self._archive.namelist())):
                target.writestr(name, _xml_bytes(self._roots[name]))
        return output.getvalue()

    # ---- styles ----

    def _style_section(self, part: str, section: str, *following: str):
        """Return the element that holds a kind of styles, adding it when it is missing."""
        if self.root(part) is None:
            self.add_part(part, odf_element(_NEW_PARTS[part]))
        root = self.root(part)
        element = root.find(section, _NAMESPACES)
        if element is None:
            element = root.makeelement(odf_name(section))
            place = next(root.iterchildren(*_odf_names(*following)), None)
            if place is None:
                root.append(element)
            else:
                place.addprevious(element)
        return element

    @cached_property
    def _named_styles(self):
        return self._style_section(
            STYLES, "office:styles", "office:automatic-styles", "office:master-styles"
        )

    @cached_property
    def _automatic_styles(self):
        return self._style_section(CONTENT, "office:automatic-styles", "office:body")

    @cached_property
    def _known_styles(self) -> set[tuple[str, str]]:
        """The named styles of the file as (family, name)."""
        return {_style_key(style) for style in self._named_styles}

    @cached_property
    def _used_names(self) -> set[str]:
        """The names of all styles, so that a new one never gets the name of another."""
        return {
            name
            for part in (CONTENT, STYLES)
            if self.root(part) is not None
            for name in self.root(part).xpath("//@style:name", namespaces=_NAMESPACES)
        }

    def require_style(self, family: str, name: str, definitions: dict) -> str:
        """Return the name of a named style; a file that lacks it gets it, with its parents.

        Args:
            family: Such as `paragraph` or `text`; `list` for a list style.
            definitions: The markup of the styles that can be added, by (family, name).
        """
        missing = name
        while missing and (family, missing) not in self._known_styles:
            style = odf_element(definitions[family, missing])
            self._named_styles.append(style)
            self.mark_changed(self._named_styles)
            self._known_styles.add((family, missing))
            missing = style.get(_PARENT_STYLE)
        return name

    def automatic_style(self, family: str, properties: str, *, parent: str | None = None) -> str:
        """Return the name of an automatic style of the content, adding it on its first use.

        Args:
            properties: The markup inside the style.
            parent: The named style it is based on.
        """
        key = (family, properties, parent)
        if key not in self._added_styles:
            style = odf_element(f'<style:style style:family="{family}">{properties}</style:style>')
            if parent:
                style.set(_PARENT_STYLE, parent)
            self._added_styles[key] = self.add_automatic_style(style)
        return self._added_styles[key]

    def add_automatic_style(self, style) -> str:
        """Add a style of any kind to the content under a new name, and return that name."""
        name = next(
            name
            for number in self._style_numbers
            if (name := f"EpicStaff{number}") not in self._used_names
        )
        style.set(_STYLE_NAME, name)
        self._automatic_styles.append(style)
        self.mark_changed(self._automatic_styles)
        return name


def _style_key(style) -> tuple[str, str]:
    family = "list" if style.tag == _LIST_STYLE else style.get(odf_name("style:family"))
    return family, style.get(_STYLE_NAME)


def _xml_bytes(root) -> bytes:
    from lxml import etree

    return etree.tostring(root.getroottree(), encoding="UTF-8", xml_declaration=True)


def open_package(storage: OfficeStorage, path: str, *, for_reading: bool = False) -> Package:
    package = Package(path, storage.read(path))
    if package.is_signed and not for_reading:
        raise OfficeToolError(
            f"'{path}' is signed, and a change would make its digital signature invalid. "
            "Nothing was written. Save a copy without the signature first."
        )
    return package


def save_package(storage: OfficeStorage, path: str, package: Package) -> None:
    storage.write(path, package.to_bytes())


# ---- the text of a Writer document ----

PARAGRAPH_TAGS = _odf_names("text:p", "text:h")
TABLE_CELL = odf_name("table:table-cell")
# LibreOffice doesn't show the text of a cell that merged cells cover.
COVERED_CELL = odf_name("table:covered-table-cell")
INDEX_TAGS = _odf_names(
    "text:table-of-content",
    "text:illustration-index",
    "text:table-index",
    "text:object-index",
    "text:user-index",
    "text:alphabetical-index",
    "text:bibliography",
)
COMMENT = odf_name("office:annotation")
COMMENT_END = odf_name("office:annotation-end")
# The same on both marks of one comment.
COMMENT_NAME = odf_name("office:name")
NOTE = odf_name("text:note")
# These hold paragraphs of their own that are not part of the text around them.
SEPARATE_TEXTS = (COMMENT, NOTE, odf_name("text:tracked-changes"), COVERED_CELL)
_DRAWINGS = odf_name("draw:*")

_LINK = odf_name("text:a")
_SPACES = odf_name("text:s")
_COUNT = odf_name("text:c")
_TAB = odf_name("text:tab")
_LINE_BREAK = odf_name("text:line-break")
_FORMATTING = _odf_names(
    "text:span", "text:a", "text:meta", "text:ruby", "text:ruby-base", "loext:content-control"
)
_HIDDEN = _odf_names("text:note", "text:ruby-text", "text:script")
# LibreOffice skips elements of any other namespace inside a paragraph, with their text.
_TEXT_NAMESPACES = _odf_names("text:", "loext:")
_WHITE_SPACE = re.compile(r"[ \t\r\n]+")

VALUE_TYPE = odf_name("office:value-type")
CELL_VALUES = _odf_names(
    "table:formula",
    "office:value",
    "office:currency",
    "office:date-value",
    "office:time-value",
    "office:boolean-value",
    "office:string-value",
)


def paragraphs(root) -> Iterator:
    """Yield the paragraphs and headings under `root`, in tables too, but not in text boxes."""
    for paragraph in root.iter(*PARAGRAPH_TAGS):
        if next(paragraph.iterancestors(*SEPARATE_TEXTS, _DRAWINGS), None) is None:
            yield paragraph


def headers_and_footers(package: Package) -> list:
    styles = package.root(STYLES)
    if styles is None:
        return []
    return [
        area
        for page_style in styles.iter(odf_name("style:master-page"))
        for area in page_style.iterchildren("{*}*")
        # Also the ones for the first page and for left pages.
        if area.tag.rpartition("}")[2].startswith(("header", "footer"))
    ]


@dataclass
class TextPiece:
    """Text that stands in one place of a paragraph, with one format."""

    # The text follows the start tag of this element (`text`) or its end tag (`tail`).
    anchor: object
    place: str
    # The outermost field the text is in, such as a date.
    field_element: object = None
    link: object = None
    # The spaces, tabs and line breaks that are elements in the file.
    elements: list = field(default_factory=list)
    parts: list[str] = field(default_factory=list)

    @cached_property
    def text(self) -> str:
        return "".join(self.parts)


def text_pieces(paragraph, *, collapses: bool = True) -> list[TextPiece]:
    """Return the text of a paragraph as LibreOffice shows it, in reading order.

    White space in the XML counts as one space, and as nothing at the start and the end.
    There is a piece behind every element that isn't text itself, also when it is empty.

    Args:
        collapses: False for a cell of Calc, which keeps the white space as it is.
    """
    pieces: list[TextPiece] = []
    is_after_space = True

    def add(raw_text: str | None) -> None:
        nonlocal is_after_space
        text = raw_text or ""
        if collapses:
            text = _WHITE_SPACE.sub(" ", text)
            if is_after_space:
                text = text.removeprefix(" ")
        if text:
            pieces[-1].parts.append(text)
            is_after_space = text[-1] == " "

    def walk(container, field_element, link) -> None:
        nonlocal is_after_space
        pieces.append(TextPiece(container, "text", field_element, link))
        add(container.text)
        for child in container:
            fixed_text = _fixed_text(child)
            if fixed_text is not None:
                pieces[-1].elements.append(child)
                pieces[-1].parts.append(fixed_text)
                is_after_space = False
            else:
                if _holds_text(child):
                    outer_field = field_element
                    if outer_field is None and child.tag not in _FORMATTING:
                        outer_field = child
                    walk(child, outer_field, child if child.tag == _LINK else link)
                pieces.append(TextPiece(child, "tail", field_element, link))
            add(child.tail)

    walk(paragraph, None, None)
    if collapses and is_after_space:
        last = next((piece for piece in reversed(pieces) if piece.parts), None)
        if last is not None:
            last.parts[-1] = last.parts[-1].removesuffix(" ")
    return pieces


def _fixed_text(element) -> str | None:
    if element.tag == _SPACES:
        return " " * int(element.get(_COUNT, "1"))
    return {_TAB: "\t", _LINE_BREAK: "\n"}.get(element.tag)


def _holds_text(element) -> bool:
    # The tag of an XML comment is a function.
    return (
        isinstance(element.tag, str)
        and element.tag.startswith(_TEXT_NAMESPACES)
        and element.tag not in _HIDDEN
    )


def paragraph_text(paragraph) -> str:
    return "".join(piece.text for piece in text_pieces(paragraph))


def field_mask(paragraph) -> list[bool]:
    """Tell for each character if LibreOffice fills it in, such as a date or an index."""
    is_in_index = next(paragraph.iterancestors(*INDEX_TAGS), None) is not None
    return [
        is_in_index or piece.field_element is not None
        for piece in text_pieces(paragraph)
        for _ in piece.text
    ]


def find_text(searched_paragraphs: Iterable, text: str, *, argument: str, path: str) -> list[tuple]:
    """Return every match of `text` as (paragraph, start, end); none is a refusal."""
    texts = ((paragraph, paragraph_text(paragraph)) for paragraph in searched_paragraphs)
    return find_matches(texts, text, argument=argument, path=path, read_tool="Writer Read Tool")


def unused_comment_names(body) -> Iterator[str]:
    """Return an endless supply of names that no comment in the document has."""
    used_names = {mark.get(COMMENT_NAME) for mark in body.iter(COMMENT, COMMENT_END)}
    names = (f"EpicStaff{number}" for number in count(1))
    return (name for name in names if name not in used_names)


def edit_paragraph(paragraph, edits: list[Edit]) -> None:
    """Replace parts of a paragraph; each replacement takes the format of its first character."""
    pieces = text_pieces(paragraph)
    edited = edit_pieces([piece.text for piece in pieces], edits)
    store_text(pieces, [[text] for text in edited])

    cell = paragraph.getparent()
    if cell.tag == TABLE_CELL and VALUE_TYPE in cell.attrib:
        # LibreOffice shows the value of a number cell, not its text.
        for name in CELL_VALUES:
            cell.attrib.pop(name, None)
        cell.set(VALUE_TYPE, "string")


def store_text(pieces: list[TextPiece], contents: list[list]) -> None:
    """Store new text in a paragraph so that no space, tab or line break gets lost.

    Args:
        pieces: All pieces of the paragraph.
        contents: For each piece its new content: texts, and elements to put between them.
    """
    texts = [part for content in contents for part in content if isinstance(part, str)]
    whole_text = "".join(texts)
    text_end = len(whole_text.rstrip(" "))
    position = 0
    for piece, content in zip(pieces, contents, strict=True):
        for element in piece.elements:
            remove_element(element)
        nodes: list = []
        for part in content:
            if not isinstance(part, str):
                nodes.append(part)
                continue
            for token in re.findall(r" +|[\n\t]|[^ \n\t]+", part):
                if token[0] == " ":
                    # Only a single space between two words stays when the XML is read again.
                    is_after_word = position > 0 and whole_text[position - 1] not in " \n\t"
                    count = len(token)
                    if is_after_word and position < text_end:
                        nodes.append(" ")
                        count -= 1
                    if count:
                        nodes.append(piece.anchor.makeelement(_SPACES, {_COUNT: str(count)}))
                elif token in "\n\t":
                    tag = _LINE_BREAK if token == "\n" else _TAB
                    nodes.append(piece.anchor.makeelement(tag))
                else:
                    nodes.append(token)
                position += len(token)
        _put(piece.anchor, piece.place, nodes)


def _put(anchor, place: str, nodes: list) -> None:
    """Replace the text at a place of the XML by texts and elements."""
    setattr(anchor, place, None)
    texts: list[str] = []
    for node in nodes:
        if isinstance(node, str):
            texts.append(node)
            continue
        if place == "text":
            anchor.insert(0, node)
        else:
            anchor.addnext(node)
        setattr(anchor, place, "".join(texts) or None)
        texts = []
        anchor, place = node, "tail"
    setattr(anchor, place, "".join(texts) or None)
