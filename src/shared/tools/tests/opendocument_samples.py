"""LibreOffice files built in memory from raw XML for the Writer and Calc tool tests, and
helpers that read a stored file back with zipfile and lxml, never with the tools' own code."""

import io
import re
import zipfile

from lxml import etree

_OASIS = "urn:oasis:names:tc:opendocument:xmlns"
_LIBREOFFICE = "urn:org:documentfoundation:names:experimental"
ODF_NAMESPACES = {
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
    "script": f"{_OASIS}:script:1.0",
    "manifest": f"{_OASIS}:manifest:1.0",
    "of": f"{_OASIS}:of:1.2",
    "dc": "http://purl.org/dc/elements/1.1/",
    "xlink": "http://www.w3.org/1999/xlink",
    "ooo": "http://openoffice.org/2004/office",
    "ooow": "http://openoffice.org/2004/writer",
    "calcext": f"{_LIBREOFFICE}:calc:xmlns:calcext:1.0",
    "loext": f"{_LIBREOFFICE}:office:xmlns:loext:1.0",
}

MEDIA_TYPES = {
    ".odt": "application/vnd.oasis.opendocument.text",
    ".ods": "application/vnd.oasis.opendocument.spreadsheet",
}
_BODY_ELEMENTS = {".odt": "office:text", ".ods": "office:spreadsheet"}
_XML_DECLARATION = '<?xml version="1.0" encoding="UTF-8"?>\n'


def _document(root: str, inner: str) -> str:
    declarations = " ".join(
        f'xmlns:{prefix}="{address}"'
        for prefix, address in ODF_NAMESPACES.items()
        if prefix != "manifest"
    )
    return f'{_XML_DECLARATION}<{root} {declarations} office:version="1.4">{inner}</{root}>'


def styles_xml(
    *, styles: str = "", automatic_styles: str = "", header: str = "", footer: str = ""
) -> str:
    """A styles.xml with one page style; `header` and `footer` hold the XML inside them."""
    header = f"<style:header>{header}</style:header>" if header else ""
    footer = f"<style:footer>{footer}</style:footer>" if footer else ""
    return _document(
        "office:document-styles",
        f"<office:styles>{styles}</office:styles>"
        '<office:automatic-styles><style:page-layout style:name="Mpm1">'
        '<style:page-layout-properties fo:page-width="21cm" fo:page-height="29.7cm" '
        'fo:margin-top="2cm" fo:margin-bottom="2cm" fo:margin-left="2cm" fo:margin-right="2cm"/>'
        f"</style:page-layout>{automatic_styles}</office:automatic-styles>"
        '<office:master-styles><style:master-page style:name="Standard" '
        f'style:page-layout-name="Mpm1">{header}{footer}</style:master-page>'
        "</office:master-styles>",
    )


def _media_type(name: str) -> str:
    if name.endswith((".xml", ".xba", ".xlb")):
        return "text/xml"
    if name.endswith(".rdf"):
        return "application/rdf+xml"
    return "image/png" if name.endswith(".png") else ""


def _manifest(kind: str, names: list[str]) -> str:
    entries = "".join(
        f' <manifest:file-entry manifest:full-path="{name}" manifest:media-type="{media_type}"/>\n'
        for name, media_type in [
            ("/", MEDIA_TYPES[kind]),
            *((name, _media_type(name)) for name in names),
        ]
    )
    return (
        f'{_XML_DECLARATION}<manifest:manifest xmlns:manifest="{ODF_NAMESPACES["manifest"]}" '
        f'manifest:version="1.4">\n{entries}</manifest:manifest>'
    )


def odf_package(
    kind: str,
    body: str,
    *,
    automatic_styles: str = "",
    styles: str | None = None,
    extra_parts: dict[str, bytes] | None = None,
) -> bytes:
    """Build a file of `kind` (".odt" or ".ods") from the XML inside its text or spreadsheet.

    `styles` is a whole styles.xml. A part in `extra_parts` with the name of a usual part,
    such as settings.xml, takes its place.
    """
    element = _BODY_ELEMENTS[kind]
    parts = {
        "content.xml": _document(
            "office:document-content",
            f"<office:automatic-styles>{automatic_styles}</office:automatic-styles>"
            f"<office:body><{element}>{body}</{element}></office:body>",
        ).encode(),
        "styles.xml": (styles or styles_xml()).encode(),
        "meta.xml": _document("office:document-meta", "<office:meta/>").encode(),
        "settings.xml": _document("office:document-settings", "<office:settings/>").encode(),
        **(extra_parts or {}),
    }
    listed = [name for name in parts if not name.startswith("META-INF/")]
    parts.setdefault("META-INF/manifest.xml", _manifest(kind, listed).encode())
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("mimetype", MEDIA_TYPES[kind], zipfile.ZIP_STORED)
        for name, data in parts.items():
            archive.writestr(name, data)
    return output.getvalue()


def without_part(content: bytes, name: str) -> bytes:
    """The package without one of its parts, and without its line in the manifest."""
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(content)) as source, zipfile.ZipFile(output, "w") as target:
        for part in source.namelist():
            data = source.read(part)
            if part == "META-INF/manifest.xml":
                data = re.sub(
                    rb' <manifest:file-entry [^>]*"%b"[^>]*/>\n' % name.encode(), b"", data
                )
            if part != name:
                target.writestr(part, data)
    return output.getvalue()


def part_xml(content: bytes, name: str):
    """The root element of one part of a package."""
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        return etree.fromstring(archive.read(name))


def find_all(element, path: str) -> list:
    return element.xpath(path, namespaces=ODF_NAMESPACES)


def odf_name(name: str) -> str:
    """`text:p` as lxml writes it: with the whole namespace in front."""
    prefix, _, local_name = name.partition(":")
    return f"{{{ODF_NAMESPACES[prefix]}}}{local_name}"


_COMMENT_MARKS = {odf_name("office:annotation"): "[", odf_name("office:annotation-end"): "]"}
_LITERALS = {odf_name("text:tab"): "\t", odf_name("text:line-break"): "\n"}
_NOT_TEXT = {odf_name("text:note"), odf_name("draw:frame"), *_COMMENT_MARKS}


def segments(paragraph, *, comment_marks: bool = False) -> list[tuple[str, str]]:
    """The text of a paragraph as ODF defines it: (text, style of the span around it).

    Neighbours of one style are joined. White space in the XML counts as one space, and as
    nothing at the start and the end of the paragraph. With `comment_marks` the text that a
    comment is attached to stands in square brackets.
    """
    joined: list[tuple[str, str]] = []
    is_after_space = True

    def add(text: str, style: str) -> None:
        if joined and joined[-1][1] == style:
            joined[-1] = (joined[-1][0] + text, style)
        elif text:
            joined.append((text, style))

    def add_collapsed(text: str | None, style: str) -> None:
        nonlocal is_after_space
        text = re.sub(r"[ \t\r\n]+", " ", text or "")
        if text:
            add(text[1:] if is_after_space and text[0] == " " else text, style)
            is_after_space = text[-1] == " "

    def walk(element, style: str) -> None:
        nonlocal is_after_space
        add_collapsed(element.text, style)
        for child in element:
            if child.tag == odf_name("text:s"):
                add(" " * int(child.get(odf_name("text:c"), "1")), style)
                is_after_space = False
            elif child.tag in _LITERALS:
                add(_LITERALS[child.tag], style)
                is_after_space = False
            elif child.tag == odf_name("text:span"):
                walk(child, child.get(odf_name("text:style-name"), ""))
            elif child.tag not in _NOT_TEXT:
                walk(child, style)
            elif comment_marks:
                add(_COMMENT_MARKS.get(child.tag, ""), style)
            add_collapsed(child.tail, style)

    walk(paragraph, "")
    if is_after_space and joined:
        text, style = joined.pop()
        add(text.removesuffix(" "), style)
    return joined


def visible_text(paragraph, *, comment_marks: bool = False) -> str:
    return "".join(text for text, _ in segments(paragraph, comment_marks=comment_marks))
