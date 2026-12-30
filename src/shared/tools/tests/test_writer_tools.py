"""The five Writer tools: what an agent reads from an .odt file and what a tool stores in it.

Rules every LibreOffice tool shares (limits, damaged files, storage refusals) are in
test_opendocument_files.py.
"""

import io
import re
import zipfile
from datetime import datetime

import pytest
from office_samples import run_tool, seed_bytes, snapshot, stored_bytes
from opendocument_samples import (
    find_all,
    odf_name,
    odf_package,
    part_xml,
    segments,
    styles_xml,
    visible_text,
    without_part,
)

PATH = "docs/report.odt"
TEMPLATE = "docs/template.odt"
OUTPUT = "docs/filled.odt"

# Named styles, because the text of headers can't use the automatic styles of the body.
BOLD_AND_ITALIC = (
    '<style:style style:name="Bold" style:family="text">'
    '<style:text-properties fo:font-weight="bold"/></style:style>'
    '<style:style style:name="Italic" style:family="text">'
    '<style:text-properties fo:font-style="italic"/></style:style>'
)


def _table(*rows: str) -> str:
    return (
        '<table:table table:name="Prices">'
        f'<table:table-column table:number-columns-repeated="2"/>{"".join(rows)}</table:table>'
    )


def _row(*cells: str) -> str:
    """A table row of ready paragraphs, one per cell."""
    return (
        "<table:table-row>"
        + "".join(
            f'<table:table-cell office:value-type="string">{cell}</table:table-cell>'
            for cell in cells
        )
        + "</table:table-row>"
    )


def _comment(text: str, *, author: str, name: str | None = None) -> str:
    """The start of a comment; without a name it is a comment on a place, not on a text."""
    name = f' office:name="{name}"' if name else ""
    return (
        f"<office:annotation{name}><dc:creator>{author}</dc:creator>"
        f"<dc:date>2026-12-28T18:28:09</dc:date><text:p>{text}</text:p></office:annotation>"
    )


def _comment_end(name: str) -> str:
    return f'<office:annotation-end office:name="{name}"/>'


def _tracked_deletion(text: str) -> str:
    """LibreOffice keeps deleted text at the start of the body; a mark shows where it was."""
    return (
        '<text:tracked-changes><text:changed-region xml:id="ct1" text:id="ct1"><text:deletion>'
        "<office:change-info><dc:creator>Ann</dc:creator>"
        "<dc:date>2026-12-28T18:28:09</dc:date></office:change-info>"
        f"<text:p>{text}</text:p></text:deletion></text:changed-region></text:tracked-changes>"
    )


DELETION_MARK = '<text:change text:change-id="ct1"/>'


def _note(kind: str, citation: str, text: str) -> str:
    return (
        f'<text:note text:id="{kind}1" text:note-class="{kind}">'
        f"<text:note-citation>{citation}</text:note-citation>"
        f"<text:note-body><text:p>{text}</text:p></text:note-body></text:note>"
    )


def _text_box(paragraph: str) -> str:
    return (
        '<draw:frame draw:name="Frame1" text:anchor-type="as-char" svg:width="5cm" '
        f'svg:height="1cm"><draw:text-box>{paragraph}</draw:text-box></draw:frame>'
    )


def _body_paragraphs(content: bytes) -> list:
    """The paragraphs and headings of the body, not those inside notes, comments or boxes,
    and not those hidden under merged cells."""
    return find_all(
        part_xml(content, "content.xml"),
        "//office:text//*[self::text:p or self::text:h][not(ancestor::text:tracked-changes or "
        "ancestor::text:note or ancestor::office:annotation or ancestor::draw:frame or "
        "ancestor::table:covered-table-cell)]",
    )


def _body_texts(content: bytes) -> list[str]:
    return [visible_text(paragraph) for paragraph in _body_paragraphs(content)]


def _table_texts(content: bytes) -> list[list[list[str]]]:
    return [
        [
            [
                "\n".join(map(visible_text, find_all(cell, "text:p")))
                for cell in find_all(row, "table:table-cell")
            ]
            for row in find_all(table, ".//table:table-row")
        ]
        for table in find_all(part_xml(content, "content.xml"), "//table:table")
    ]


# ---- styles ----


def _style_elements(content: bytes, element: str) -> list:
    """The styles that the text of the body can use."""
    return [
        *find_all(part_xml(content, "styles.xml"), f"//office:styles/{element}"),
        *find_all(part_xml(content, "content.xml"), f"//office:automatic-styles/{element}"),
    ]


def _properties(content: bytes, family: str, name: str) -> dict[str, str]:
    """The formatting a style gives, its own ahead of what comes from its parents."""
    styles = {
        style.get(odf_name("style:name")): style
        for style in _style_elements(content, "style:style")
        if style.get(odf_name("style:family")) == family
    }
    found: dict[str, str] = {}
    while name in styles:
        style = styles.pop(name)
        for properties in style:
            for attribute, value in properties.items():
                found.setdefault(attribute, value)
        name = style.get(odf_name("style:parent-style-name"))
    return found


def _formats(content: bytes, paragraph) -> dict[str, set[str]]:
    """What is special about each piece of a paragraph: text -> any of the names below."""
    formats = {}
    for text, style in segments(paragraph):
        properties = _properties(content, "text", style)
        wanted = {
            "bold": properties.get(odf_name("fo:font-weight")) == "bold",
            "italic": properties.get(odf_name("fo:font-style")) == "italic",
            "strike": properties.get(odf_name("style:text-line-through-style"), "none") != "none",
            "font": bool(
                properties.keys() & {odf_name("style:font-name"), odf_name("fo:font-family")}
            ),
        }
        formats[text.strip()] = {name for name, is_set in wanted.items() if is_set}
    return formats


STYLE_FAMILIES = {
    odf_name("text:p"): "paragraph",
    odf_name("text:h"): "paragraph",
    odf_name("text:span"): "text",
    odf_name("text:a"): "text",
    odf_name("table:table"): "table",
    odf_name("table:table-column"): "table-column",
    odf_name("table:table-row"): "table-row",
    odf_name("table:table-cell"): "table-cell",
}


def _undefined_styles(content: bytes) -> set[tuple[str, str]]:
    """The styles that the body or another style names, but the file doesn't define."""
    styles = _style_elements(content, "style:style")
    defined = {
        *((s.get(odf_name("style:family")), s.get(odf_name("style:name"))) for s in styles),
        *(
            ("list", style.get(odf_name("style:name")))
            for style in _style_elements(content, "text:list-style")
        ),
    }
    used = set()
    for style in styles:
        family = style.get(odf_name("style:family"))
        used.add((family, style.get(odf_name("style:parent-style-name"))))
        used.add(("list", style.get(odf_name("style:list-style-name"))))
    for element in part_xml(content, "content.xml").iter(*STYLE_FAMILIES):
        for attribute in ("text:style-name", "text:visited-style-name", "table:style-name"):
            used.add((STYLE_FAMILIES[element.tag], element.get(odf_name(attribute))))
    for element in part_xml(content, "content.xml").iter(odf_name("text:list")):
        used.add(("list", element.get(odf_name("text:style-name"))))
    return {(family, name) for family, name in used - defined if name}


def _list_items(content: bytes) -> list[tuple[str, str, int, int]]:
    """The list items as LibreOffice shows them: (text, bullet or number, number, level)."""
    levels = {
        (style.get(odf_name("style:name")), int(level.get(odf_name("text:level")))): level
        for style in _style_elements(content, "text:list-style")
        for level in style
    }
    items = []

    def walk(element, style: str | None, depth: int, next_number: dict) -> None:
        style = element.get(odf_name("text:style-name"), style)
        level = levels.get((style, depth))
        kind = "none" if level is None else level.tag.rpartition("-")[2]
        is_continued = (
            element.get(odf_name("text:continue-numbering")) == "true"
            or element.get(odf_name("text:continue-list")) is not None
        )
        start = 1 if level is None else int(level.get(odf_name("text:start-value"), "1"))
        number = next_number.get(style, start) if is_continued else start
        for item in find_all(element, "text:list-item"):
            number = int(item.get(odf_name("text:start-value"), number))
            items.extend(
                (visible_text(paragraph), kind, number, depth)
                for paragraph in find_all(item, "text:p")
            )
            for inner in find_all(item, "text:list"):
                walk(inner, style, depth + 1, {})
            number += 1
        next_number[style] = number

    next_number: dict = {}
    for outer in find_all(
        part_xml(content, "content.xml"), "//text:list[not(ancestor::text:list)]"
    ):
        walk(outer, None, 1, next_number)
    return items


def _pages(content: bytes) -> dict[str, int]:
    """The page that each text of the body is on, counting page breaks only."""
    page = 1
    pages = {}
    for paragraph in _body_paragraphs(content):
        style = _properties(content, "paragraph", paragraph.get(odf_name("text:style-name")))
        page += style.get(odf_name("fo:break-before")) == "page"
        pages[visible_text(paragraph)] = page
        page += style.get(odf_name("fo:break-after")) == "page"
    return pages


# ---- read ----


def _blocks(text: str) -> dict[int, str]:
    """The numbered blocks of the read tool's answer: number -> text."""
    parts = re.split(r"^\[(\d+)\] ", text, flags=re.MULTILINE)
    return {
        int(number): block.rstrip("\n")
        for number, block in zip(parts[1::2], parts[2::2], strict=True)
    }


NUMBERS_IN_STYLES = (
    '<text:list-style style:name="Numbers"><text:list-level-style-number text:level="1" '
    'style:num-format="1" style:num-suffix="."/></text:list-style>'
)
BULLETS_WITH_NUMBERS_INSIDE = (
    '<text:list-style style:name="L1"><text:list-level-style-bullet text:level="1" '
    'text:bullet-char="•"/><text:list-level-style-number text:level="2" style:num-format="1"/>'
    "</text:list-style>"
)

EVERY_KIND_OF_CONTENT = "".join(
    [
        _tracked_deletion("90"),
        (
            '<text:sequence-decls><text:sequence-decl text:display-outline-level="0" '
            'text:name="Table"/></text:sequence-decls>'
        ),
        '<text:h text:style-name="Heading_20_1" text:outline-level="1">Report</text:h>',
        (
            f"<text:p>Intro {_comment('Check this', author='Ann', name='c1')}<text:span>text"
            f"</text:span>{_comment_end('c1')} here{_comment('In general', author='Bob')}</text:p>"
        ),
        "<text:p/>",
        (
            '<text:list text:style-name="L1"><text:list-item><text:p>apple</text:p>'
            "<text:list><text:list-item><text:p>wash it</text:p></text:list-item></text:list>"
            "</text:list-item><text:list-item><text:p>pear</text:p></text:list-item></text:list>"
        ),
        (
            '<text:list text:style-name="Numbers"><text:list-item><text:p>first</text:p>'
            "</text:list-item><text:list-item><text:p>second</text:p></text:list-item></text:list>"
        ),
        f"<text:p>Total is {DELETION_MARK}100</text:p>",
        (
            '<text:p>See <text:a xlink:type="simple" xlink:href="https://example.com/a">our '
            "<text:span>site</text:span></text:a></text:p>"
        ),
        '<text:section text:name="Terms"><text:p>Inside a section</text:p></text:section>',
        (
            '<text:table-of-content text:name="Contents1"><text:table-of-content-source/>'
            '<text:index-body><text:index-title text:name="Title1"><text:p>Contents</text:p>'
            "</text:index-title><text:p>Prices 1</text:p></text:index-body></text:table-of-content>"
        ),
        "<text:p>  a <text:s/>b \n  c<text:tab/>d<text:line-break/>e\n   f</text:p>",
        '<text:h text:outline-level="2">Prices</text:h>',
        _table(
            "<table:table-header-rows>"
            + _row("<text:p>Item</text:p>", "<text:p>Price</text:p>")
            + "</table:table-header-rows>",
            _row("<text:p>Desk | chair</text:p>", "<text:p>100</text:p>"),
        ),
        f"<text:p>Box {_text_box('<text:p>In a box</text:p>')}follows</text:p>",
        (
            f"<text:p>Notes{_note('footnote', '1', 'See page 5')} and "
            f"more{_note('endnote', 'i', 'From the shop')}</text:p>"
        ),
        "<text:p>The end</text:p>",
    ]
)


def test_read_shows_every_kind_of_content_in_document_order(patched_storage, fake_client):
    styles = styles_xml(
        styles=NUMBERS_IN_STYLES,
        header="<text:p>Page header</text:p>",
        footer="<text:p>Page <text:page-number>1</text:page-number></text:p>",
    )
    content = odf_package(
        ".odt",
        EVERY_KIND_OF_CONTENT,
        automatic_styles=BULLETS_WITH_NUMBERS_INSIDE,
        styles=styles,
    )
    seed_bytes(fake_client, PATH, content)

    text = run_tool("writer_read_tool", file_path=PATH)

    body, *rest = re.split(
        r"^(Headers and footers|Footnotes and endnotes|Comments):$", text, flags=re.MULTILINE
    )
    blocks = _blocks(body)
    nested, table = blocks.pop(4), blocks.pop(15)
    assert blocks == {
        1: "# Report",
        2: "Intro text here",
        3: "- apple",
        5: "- pear",
        6: "1. first",
        7: "1. second",
        8: "Total is 100",
        9: "See [our site](https://example.com/a)",
        10: "Inside a section",
        11: "Contents",
        12: "Prices 1",
        13: "a  b c\td\ne f",
        14: "## Prices",
        16: "Box follows",
        17: "Notes and more",
        18: "The end",
    }
    assert re.fullmatch(r"\s+1\. wash it", nested)
    rows = [
        [cell.strip() for cell in re.split(r"(?<!\\)\|", line.strip())[1:-1]]
        for line in table.splitlines()
    ]
    assert rows[0] == ["Item", "Price"]
    assert all(re.fullmatch(r":?-+:?", cell) for cell in rows[1])
    assert rows[2:] == [[r"Desk \| chair", "100"]]

    after_the_body = {
        title: lines.strip().splitlines()
        for title, lines in zip(rest[::2], rest[1::2], strict=True)
    }
    assert after_the_body == {
        "Headers and footers": ["Page header", "Page 1"],
        "Footnotes and endnotes": ["- [1] See page 5", "- [i] From the shop"],
        "Comments": ['- Ann on "text": Check this', "- Bob: In general"],
    }


def test_read_pages_through_a_long_document(patched_storage, fake_client):
    body = "".join(f"<text:p>paragraph {number}</text:p>" for number in range(1, 451))
    seed_bytes(fake_client, PATH, odf_package(".odt", body))

    first = run_tool("writer_read_tool", file_path=PATH)
    middle = run_tool("writer_read_tool", file_path=PATH, offset=201, limit=100)
    last = run_tool("writer_read_tool", file_path=PATH, offset=301)

    assert re.findall(r"^\[(\d+)\] paragraph \1$", first, re.MULTILINE) == [
        str(n) for n in range(1, 201)
    ]
    assert "Showing blocks 1-200 of 450. Pass offset=201 to read on." in first
    assert re.findall(r"^\[(\d+)\] ", middle, re.MULTILINE) == [str(n) for n in range(201, 301)]
    assert "Showing blocks 201-300 of 450. Pass offset=301 to read on." in middle
    assert re.findall(r"^\[(\d+)\] ", last, re.MULTILINE) == [str(n) for n in range(301, 451)]
    assert "Pass offset=" not in last


# ---- write ----

MARKDOWN = """\
# Quarterly report

## Prices

Plain **bold**, *italic*, ~~gone~~ and `code` words.

- apple
  - green apple
- pear

1. wash
2. dry

| Item | Price |
|---|---|
| Desk | 100 |

> Said by Ann

```
if ready:
    go  now
```

First page
---
Last page
"""


def test_write_create_makes_a_real_writer_document(patched_storage, fake_client):
    run_tool("writer_write_tool", file_path=PATH, content=MARKDOWN)

    content = stored_bytes(fake_client, PATH)
    headings = find_all(part_xml(content, "content.xml"), "//text:h")
    assert [
        (visible_text(heading), heading.get(odf_name("text:outline-level"))) for heading in headings
    ] == [("Quarterly report", "1"), ("Prices", "2")]

    paragraphs = {visible_text(paragraph): paragraph for paragraph in _body_paragraphs(content)}
    assert _formats(content, paragraphs["Plain bold, italic, gone and code words."]) == {
        "Plain": set(),
        "bold": {"bold"},
        ",": set(),
        "italic": {"italic"},
        "gone": {"strike"},
        "and": set(),
        "code": {"font"},
        "words.": set(),
    }
    assert _list_items(content) == [
        ("apple", "bullet", 1, 1),
        ("green apple", "bullet", 1, 2),
        ("pear", "bullet", 2, 1),
        ("wash", "number", 1, 1),
        ("dry", "number", 2, 1),
    ]
    assert _table_texts(content) == [[["Item", "Price"], ["Desk", "100"]]]
    assert "Said by Ann" in paragraphs
    assert "if ready:\n    go  now" in "\n".join(paragraphs)

    pages = _pages(content)
    assert (pages["Quarterly report"], pages["First page"], pages["Last page"]) == (1, 1, 2)


def test_a_new_document_is_a_complete_package(patched_storage, fake_client):
    run_tool("writer_write_tool", file_path=PATH, content=MARKDOWN)

    content = stored_bytes(fake_client, PATH)
    media_type = "application/vnd.oasis.opendocument.text"
    with zipfile.ZipFile(io.BytesIO(content)) as package:
        assert package.testzip() is None
        first = package.infolist()[0]
        assert (first.filename, first.compress_type) == ("mimetype", zipfile.ZIP_STORED)
        assert package.read("mimetype") == media_type.encode()
        parts = {name for name in package.namelist() if not name.startswith("META-INF/")}
    entries = {
        entry.get(odf_name("manifest:full-path")): entry.get(odf_name("manifest:media-type"))
        for entry in find_all(part_xml(content, "META-INF/manifest.xml"), "//manifest:file-entry")
    }
    assert entries.pop("/") == media_type
    assert set(entries) == parts - {"mimetype"}
    assert {"content.xml", "styles.xml"} <= parts
    assert _undefined_styles(content) == set()


@pytest.mark.parametrize("address", ["https://example.com/a?b=1&c=2", "mailto:ann@example.com"])
def test_write_makes_a_link_for_a_web_or_mail_address(patched_storage, fake_client, address):
    run_tool("writer_write_tool", file_path=PATH, content=f"See [the page]({address}).")

    content = stored_bytes(fake_client, PATH)
    links = find_all(part_xml(content, "content.xml"), "//text:a")
    assert [(visible_text(link), link.get(odf_name("xlink:href"))) for link in links] == [
        ("the page", address)
    ]
    assert _body_texts(content) == ["See the page."]


@pytest.mark.parametrize(
    "address",
    [
        "//server/share",
        "smb://server/share",
        "macro:///Standard.Module1.Main",
        "vnd.sun.star.script:Standard.Module1.Main?language=Basic&location=document",
    ],
)
def test_write_shows_any_other_address_as_plain_text(patched_storage, fake_client, address):
    run_tool("writer_write_tool", file_path=PATH, content=f"See [the page]({address}).")

    content = stored_bytes(fake_client, PATH)
    (text,) = _body_texts(content)
    assert "the page" in text
    assert address in text
    assert find_all(part_xml(content, "content.xml"), "//@xlink:href") == []


def test_every_written_numbered_list_starts_at_one(patched_storage, fake_client):
    run_tool(
        "writer_write_tool",
        file_path=PATH,
        content="1. one\n2. two\n   1. inner\n3. three\n\nBetween\n\n1. alpha\n2. beta\n",
    )
    run_tool("writer_write_tool", file_path=PATH, content="1. appended\n2. last\n", mode="append")

    assert _list_items(stored_bytes(fake_client, PATH)) == [
        ("one", "number", 1, 1),
        ("two", "number", 2, 1),
        ("inner", "number", 1, 2),
        ("three", "number", 3, 1),
        ("alpha", "number", 1, 1),
        ("beta", "number", 2, 1),
        ("appended", "number", 1, 1),
        ("last", "number", 2, 1),
    ]


def test_a_numbered_list_goes_on_after_a_table_inside_it(patched_storage, fake_client):
    run_tool(
        "writer_write_tool",
        file_path=PATH,
        content="1. one\n2. two\n\n   | a |\n   |---|\n   | b |\n\n3. three\n4. four\n",
    )

    content = stored_bytes(fake_client, PATH)
    assert _body_texts(content) == ["one", "two", "a", "b", "three", "four"]
    assert [(text, number) for text, _, number, _ in _list_items(content)] == [
        ("one", 1),
        ("two", 2),
        ("three", 3),
        ("four", 4),
    ]
    assert _table_texts(content) == [[["a"], ["b"]]]
    # LibreOffice drops a table that is stored inside a list.
    assert find_all(part_xml(content, "content.xml"), "//text:list//table:table") == []


def _existing_document() -> bytes:
    """It has its own look for headings, and automatic styles with the names everybody uses."""
    return odf_package(
        ".odt",
        '<text:p text:style-name="P1">Kept <text:span text:style-name="T1">bold</text:span>'
        "</text:p>",
        automatic_styles=(
            '<style:style style:name="P1" style:family="paragraph">'
            '<style:paragraph-properties fo:break-before="page"/></style:style>'
            '<style:style style:name="T1" style:family="text">'
            '<style:text-properties fo:font-weight="bold"/></style:style>'
        ),
        styles=styles_xml(
            styles='<style:style style:name="Heading_20_1" style:display-name="Heading 1" '
            'style:family="paragraph"><style:text-properties fo:color="#aa0000"/></style:style>'
        ),
    )


def test_write_create_refuses_an_existing_file(patched_storage, fake_client):
    original = seed_bytes(fake_client, PATH, _existing_document())

    text = run_tool("writer_write_tool", file_path=PATH, content="New", mode="create")

    assert "already exists" in text
    assert stored_bytes(fake_client, PATH) == original


def test_write_append_adds_after_what_was_there_in_the_look_of_the_document(
    patched_storage, fake_client
):
    seed_bytes(fake_client, PATH, _existing_document())

    run_tool("writer_write_tool", file_path=PATH, content="# Added\n\nNew *text*", mode="append")

    content = stored_bytes(fake_client, PATH)
    assert _body_texts(content) == ["Kept bold", "Added", "New text"]
    kept, heading, new = _body_paragraphs(content)
    assert _formats(content, kept) == {"Kept": set(), "bold": {"bold"}}
    assert _formats(content, new) == {"New": set(), "text": {"italic"}}
    assert set(_pages(content).values()) == {2}
    look = _properties(content, "paragraph", heading.get(odf_name("text:style-name")))
    assert look[odf_name("fo:color")] == "#aa0000"


@pytest.mark.parametrize("used", ["Standard", "Text_20_body"])
def test_appended_paragraphs_get_the_style_the_document_uses(patched_storage, fake_client, used):
    # LibreOffice adds both styles to every document, so what counts is which one is used.
    both = "".join(
        f'<style:style style:name="{name}" style:family="paragraph"/>'
        for name in ("Standard", "Text_20_body")
    )
    document = odf_package(
        ".odt", f'<text:p text:style-name="{used}">Kept</text:p>', styles=styles_xml(styles=both)
    )
    seed_bytes(fake_client, PATH, document)

    run_tool("writer_write_tool", file_path=PATH, content="New", mode="append")

    paragraphs = _body_paragraphs(stored_bytes(fake_client, PATH))
    assert [paragraph.get(odf_name("text:style-name")) for paragraph in paragraphs] == [used] * 2


@pytest.mark.parametrize("has_styles_part", [True, False])
def test_append_adds_the_styles_that_the_document_lacks(
    patched_storage, fake_client, has_styles_part
):
    document = odf_package(".odt", "<text:p>Kept</text:p>")
    if not has_styles_part:
        document = without_part(document, "styles.xml")
    seed_bytes(fake_client, PATH, document)

    run_tool("writer_write_tool", file_path=PATH, content=MARKDOWN, mode="append")

    content = stored_bytes(fake_client, PATH)
    assert _body_texts(content)[:2] == ["Kept", "Quarterly report"]
    assert _undefined_styles(content) == set()
    listed = find_all(part_xml(content, "META-INF/manifest.xml"), "//@manifest:full-path")
    assert listed.count("styles.xml") == 1
    assert [(text, kind) for text, kind, _, _ in _list_items(content)] == [
        ("apple", "bullet"),
        ("green apple", "bullet"),
        ("pear", "bullet"),
        ("wash", "number"),
        ("dry", "number"),
    ]


def test_write_replace_overwrites_the_file(patched_storage, fake_client):
    seed_bytes(fake_client, PATH, _existing_document())

    run_tool("writer_write_tool", file_path=PATH, content="New text", mode="replace")

    assert _body_texts(stored_bytes(fake_client, PATH)) == ["New text"]


# ---- edit ----

# place -> (part, path of the paragraph in it)
PLACES = {
    "body": ("content.xml", "//office:text/text:p"),
    "table": ("content.xml", "//table:table-cell/text:p"),
    "header": ("styles.xml", "//style:header/text:p"),
    "footer": ("styles.xml", "//style:footer/text:p"),
    "text-box": ("content.xml", "//draw:text-box/text:p"),
}


def _document_with(paragraph: str, place: str = "body") -> bytes:
    if place in ("header", "footer"):
        body, page = "<text:p>Body</text:p>", {place: paragraph}
    else:
        page = {}
        body = {
            "body": paragraph,
            "table": _table(_row(paragraph, "<text:p>Other</text:p>")),
            "text-box": f"<text:p>{_text_box(paragraph)}</text:p>",
        }[place]
    return odf_package(".odt", body, styles=styles_xml(styles=BOLD_AND_ITALIC, **page))


def _paragraph_in(content: bytes, place: str = "body"):
    part, path = PLACES[place]
    return find_all(part_xml(content, part), path)[0]


@pytest.mark.parametrize("place", ["body", "table", "header", "footer"])
def test_edit_replaces_text_split_over_spans_and_keeps_the_other_formatting(
    patched_storage, fake_client, place
):
    paragraph = (
        '<text:p>Dear <text:span text:style-name="Bold">Cli</text:span>'
        '<text:span text:style-name="Italic">ent, wel</text:span>come\n   home</text:p>'
    )
    seed_bytes(fake_client, PATH, _document_with(paragraph, place))

    run_tool("writer_edit_tool", file_path=PATH, old_text="Client", new_text="Partner")

    assert segments(_paragraph_in(stored_bytes(fake_client, PATH), place)) == [
        ("Dear ", ""),
        ("Partner", "Bold"),
        (", wel", "Italic"),
        ("come home", ""),
    ]


@pytest.mark.parametrize(
    ("old_text", "new_text", "expected"),
    [
        ("Total:  100 EUR", "Sum: 90 EUR", "Sum: 90 EUR net"),
        # The match starts at the second of two spaces that are one element in the file.
        (" 100", " 90", "Total:  90 EUR net"),
        ("EUR net", "EUR", "Total:  100 EUR"),
    ],
)
def test_edit_finds_text_as_it_is_shown_not_as_it_is_stored(
    patched_storage, fake_client, old_text, new_text, expected
):
    paragraph = (
        '<text:p>\n  Total:<text:s text:c="2"/>100\n    EUR <text:span>net</text:span></text:p>'
    )
    seed_bytes(fake_client, PATH, _document_with(paragraph))

    run_tool("writer_edit_tool", file_path=PATH, old_text=old_text, new_text=new_text)

    assert visible_text(_paragraph_in(stored_bytes(fake_client, PATH))) == expected


@pytest.mark.parametrize(
    "new_text", ["  two  spaces\n a line\n\n\tand a\ttab   ", "one space at the end "]
)
def test_edit_stores_line_breaks_tabs_and_spaces_so_that_they_stay(
    patched_storage, fake_client, new_text
):
    seed_bytes(fake_client, PATH, _document_with("<text:p>OLD</text:p>"))

    run_tool("writer_edit_tool", file_path=PATH, old_text="OLD", new_text=new_text)

    assert visible_text(_paragraph_in(stored_bytes(fake_client, PATH))) == new_text


def _document_with_repeated_text() -> bytes:
    return odf_package(
        ".odt",
        "<text:p>draft one, draft two</text:p>"
        + _table(_row("<text:p>draft three</text:p>", "<text:p>Other</text:p>")),
    )


@pytest.mark.parametrize(
    ("searched", "expected"), [("missing", "not found"), ("draft", "found 3 times")]
)
@pytest.mark.parametrize(
    ("tool", "text_argument", "arguments"),
    [
        ("writer_edit_tool", "old_text", {"new_text": "final"}),
        ("writer_comment_tool", "text", {"comment": "Check it"}),
    ],
    ids=["edit", "comment"],
)
def test_text_that_does_not_occur_once_is_refused(
    patched_storage, fake_client, tool, text_argument, arguments, searched, expected
):
    original = seed_bytes(fake_client, PATH, _document_with_repeated_text())

    text = run_tool(tool, file_path=PATH, **{text_argument: searched}, **arguments)

    assert expected in text
    assert stored_bytes(fake_client, PATH) == original


def test_edit_replace_all_replaces_every_occurrence(patched_storage, fake_client):
    seed_bytes(fake_client, PATH, _document_with_repeated_text())

    run_tool(
        "writer_edit_tool", file_path=PATH, old_text="draft", new_text="final", replace_all=True
    )

    assert _body_texts(stored_bytes(fake_client, PATH)) == [
        "final one, final two",
        "final three",
        "Other",
    ]


def test_edit_refuses_to_replace_over_ten_thousand_matches(patched_storage, fake_client):
    original = seed_bytes(
        fake_client, PATH, odf_package(".odt", f"<text:p>{'draft ' * 10_001}</text:p>")
    )

    text = run_tool(
        "writer_edit_tool", file_path=PATH, old_text="draft", new_text="final", replace_all=True
    )

    assert "10,000" in text
    assert stored_bytes(fake_client, PATH) == original


def test_edit_leaves_deleted_hidden_and_separate_texts_alone(patched_storage, fake_client):
    deletion = _tracked_deletion("90 EUR, discount")
    comment = _comment("90 EUR, discount", author="Ann", name="c1")
    note = _note("footnote", "1", "90 EUR, discount")
    box = _text_box("<text:p>90 EUR, discount</text:p>")
    paragraph = (
        f"<text:p>{comment}Price{_comment_end('c1')}: {DELETION_MARK}90 EUR{note} net{box}</text:p>"
    )
    merged = (
        '<table:table-row><table:table-cell table:number-columns-spanned="2">'
        "<text:p>Merged</text:p></table:table-cell><table:covered-table-cell>"
        "<text:p>90 EUR, discount</text:p></table:covered-table-cell></table:table-row>"
    )
    body = deletion + paragraph + _table(merged)
    seed_bytes(fake_client, PATH, odf_package(".odt", body))

    text = run_tool("writer_edit_tool", file_path=PATH, old_text="discount", new_text="bonus")
    run_tool("writer_edit_tool", file_path=PATH, old_text="90 EUR", new_text="100 EUR")

    assert "not found" in text
    content = stored_bytes(fake_client, PATH)
    assert _body_texts(content) == ["Price: 100 EUR net", "Merged"]
    root = part_xml(content, "content.xml")
    assert [
        "".join(paragraph.itertext())
        for path in (
            "//text:deletion",
            "//office:annotation",
            "//text:note-body",
            "//draw:text-box",
            "//table:covered-table-cell",
        )
        for paragraph in find_all(root, f"{path}/text:p")
    ] == ["90 EUR, discount"] * 5
    assert len(find_all(root, "//text:change | //office:annotation-end | //text:note")) == 3


# ---- text that LibreOffice writes itself ----


def _date(text: str) -> str:
    return f'<text:p>On <text:date text:date-value="2026-12-28">{text}</text:date></text:p>'


def _reference(text: str) -> str:
    return (
        '<text:p>See <text:bookmark-ref text:reference-format="text" text:ref-name="b1">'
        f"{text}</text:bookmark-ref></text:p>"
    )


def _index(kind: str):
    def build(text: str) -> str:
        return (
            f'<text:{kind} text:name="Index1"><text:{kind}-source/><text:index-body>'
            f"<text:p>{text}<text:tab/>1</text:p></text:index-body></text:{kind}>"
        )

    return build


FIELDS = pytest.mark.parametrize(
    "field",
    [_date, _reference, _index("table-of-content"), _index("alphabetical-index")],
    ids=["date", "reference", "table-of-contents", "alphabetical-index"],
)


@FIELDS
def test_edit_changes_text_outside_fields_only(patched_storage, fake_client, field):
    only_in_a_field = seed_bytes(fake_client, PATH, _document_with(field("28 December")))
    refusal = run_tool("writer_edit_tool", file_path=PATH, old_text="December", new_text="May")
    after_the_refusal = stored_bytes(fake_client, PATH)

    both = field("28 December") + "<text:p>In December</text:p>"
    seed_bytes(fake_client, PATH, _document_with(both))
    run_tool("writer_edit_tool", file_path=PATH, old_text="December", new_text="May")

    assert "field" in refusal
    assert after_the_refusal == only_in_a_field
    in_the_field, outside = _body_texts(stored_bytes(fake_client, PATH))
    assert "28 December" in in_the_field
    assert outside == "In May"


# ---- fill a template ----


@pytest.mark.parametrize("place", PLACES)
def test_fill_replaces_placeholders_split_over_spans(patched_storage, fake_client, place):
    paragraph = (
        '<text:p>Dear <text:span text:style-name="Bold">{{cli</text:span>'
        '<text:span text:style-name="Bold">ent}}</text:span> in {{\n  city }}</text:p>'
    )
    template = seed_bytes(fake_client, TEMPLATE, _document_with(paragraph, place))

    text = run_tool(
        "writer_fill_template_tool",
        template_path=TEMPLATE,
        output_path=OUTPUT,
        values=[{"name": "client", "value": "ACME"}, {"name": "city", "value": "Paris"}],
    )

    assert segments(_paragraph_in(stored_bytes(fake_client, OUTPUT), place)) == [
        ("Dear ", ""),
        ("ACME", "Bold"),
        (" in Paris", ""),
    ]
    assert "Not filled" not in text
    assert "Not in the template" not in text
    assert stored_bytes(fake_client, TEMPLATE) == template


@pytest.mark.parametrize("kind", ["plain", "header", "repeated"])
@pytest.mark.parametrize(
    "rows", [[["Desk", "100"], ["Lamp", "20"]], []], ids=["two-items", "no-items"]
)
def test_fill_repeats_a_table_row_once_per_item(patched_storage, fake_client, rows, kind):
    item_row = _row(
        '<text:p xml:id="title"><text:span text:style-name="Bold">{{items.title}}</text:span>'
        "</text:p>",
        "<text:p>{{items.price}}</text:p>",
    ).replace("<table:table-row>", '<table:table-row table:style-name="ItemRow">')
    if kind == "header":
        item_row = f"<table:table-header-rows>{item_row}</table:table-header-rows>"
    elif kind == "repeated":
        # LibreOffice Writer shows such a row once, whatever the number.
        item_row = item_row.replace(" ", ' table:number-rows-repeated="3" ', 1)
    table = _table(
        item_row,
        _row("<text:p>Total</text:p>", "<text:p>{{total}}</text:p>"),
    )
    row_style = (
        '<style:style style:name="ItemRow" style:family="table-row">'
        '<style:table-row-properties style:min-row-height="1cm"/></style:style>'
    )
    seed_bytes(
        fake_client,
        TEMPLATE,
        odf_package(
            ".odt", table, automatic_styles=row_style, styles=styles_xml(styles=BOLD_AND_ITALIC)
        ),
    )

    run_tool(
        "writer_fill_template_tool",
        template_path=TEMPLATE,
        output_path=OUTPUT,
        values=[{"name": "total", "value": "120"}],
        tables=[{"name": "items", "columns": ["title", "price"], "rows": rows}],
    )

    content = stored_bytes(fake_client, OUTPUT)
    assert _table_texts(content) == [[*rows, ["Total", "120"]]]
    root = part_xml(content, "content.xml")
    item_rows = find_all(root, '//table:table-row[@table:style-name="ItemRow"]')
    assert [
        [segments(paragraph) for paragraph in find_all(row, ".//text:p")] for row in item_rows
    ] == [[[(title, "Bold")], [(price, "")]] for title, price in rows]
    assert find_all(root, "//@table:number-rows-repeated") == []
    # The same id twice would make the XML invalid.
    assert len(find_all(root, "//@xml:id")) <= 1
    # A group of header rows with nothing in it isn't valid.
    assert find_all(root, "//table:table-header-rows[not(table:table-row)]") == []


def test_fill_keeps_the_comments_in_every_copy_of_a_row(patched_storage, fake_client):
    """LibreOffice finds the end of a comment, and what an answer belongs to, by the name."""
    answer = _comment("Done", author="Bob", name="c2").replace(
        " office:name", ' loext:parent-name="c1" office:name'
    )
    item = (
        f"{_comment('Check', author='Ann', name='c1')}{answer}{{{{items.title}}}}"
        f"{_comment_end('c1')}{_comment_end('c2')}{_comment('In general', author='Ann')}"
    )
    # A name the tool could give, left from an earlier comment.
    other = f"{_comment('Seen', author='Bob', name='EpicStaff2')}Total{_comment_end('EpicStaff2')}"
    table = _table(_row(f"<text:p>{item}</text:p>"), _row(f"<text:p>{other}</text:p>"))
    seed_bytes(fake_client, TEMPLATE, odf_package(".odt", table))

    run_tool(
        "writer_fill_template_tool",
        template_path=TEMPLATE,
        output_path=OUTPUT,
        values=[],
        tables=[{"name": "items", "columns": ["title"], "rows": [["Desk"], ["Lamp"], ["Rug"]]}],
    )

    content = stored_bytes(fake_client, OUTPUT)
    *copies, total = _body_paragraphs(content)
    assert [visible_text(line) for line in (*copies, total)] == ["Desk", "Lamp", "Rug", "Total"]
    for line in copies:
        comment, reply, unnamed = find_all(line, "office:annotation")
        names = [mark.get(odf_name("office:name")) for mark in (comment, reply)]
        assert find_all(line, "office:annotation-end/@office:name") == names
        assert reply.get(odf_name("loext:parent-name")) == names[0]
        assert unnamed.get(odf_name("office:name")) is None
        assert find_all(line, "office:annotation/text:p/text()") == ["Check", "Done", "In general"]
    all_names = find_all(part_xml(content, "content.xml"), "//office:annotation/@office:name")
    assert len(all_names) == len(set(all_names)) == 7


def test_fill_keeps_placeholders_in_values_literal_and_reports_the_leftovers(
    patched_storage, fake_client
):
    body = (
        "<text:p>{{client}} in {{city}}, {{fax}}</text:p>"
        + _date("{{phone}}")
        + _table(_row("<text:p>{{items.title}}</text:p>"))
    )
    seed_bytes(fake_client, TEMPLATE, odf_package(".odt", body))

    text = run_tool(
        "writer_fill_template_tool",
        template_path=TEMPLATE,
        output_path=OUTPUT,
        values=[
            {"name": "client", "value": "{{city}}"},
            {"name": "city", "value": "{{client}}"},
            # LibreOffice would put the old text back, because this one is in a date field.
            {"name": "phone", "value": "123"},
            {"name": "zip", "value": "75001"},
        ],
        tables=[{"name": "items", "columns": ["title"], "rows": [["{{city}}"]]}],
    )

    assert _body_texts(stored_bytes(fake_client, OUTPUT)) == [
        "{{city}} in {{client}}, {{fax}}",
        "On {{phone}}",
        "{{city}}",
    ]
    assert re.search(r"Not filled: fax, phone(?!,|\w)", text)
    assert re.search(r"Not in the template: zip(?!,|\w)", text)


# ---- cells that hold a value ----


@pytest.mark.parametrize(
    ("tool", "arguments", "output"),
    [
        (
            "writer_edit_tool",
            {"file_path": PATH, "old_text": "{{price}}", "new_text": "250"},
            PATH,
        ),
        (
            "writer_fill_template_tool",
            {
                "template_path": PATH,
                "output_path": OUTPUT,
                "values": [{"name": "price", "value": "250"}],
            },
            OUTPUT,
        ),
    ],
    ids=["edit", "fill"],
)
@pytest.mark.parametrize(
    "value",
    [
        'office:value-type="float" office:value="100" table:formula="ooow:10*10"',
        'office:value-type="date" office:date-value="2026-12-28"',
    ],
    ids=["number", "date"],
)
def test_a_changed_table_cell_shows_its_text_not_its_old_value(
    patched_storage, fake_client, tool, arguments, output, value
):
    """LibreOffice shows the value of a cell with a number format, whatever its text says."""
    row = (
        f'<table:table-row><table:table-cell table:style-name="Price" {value}>'
        '<text:p>{{price}}</text:p></table:table-cell><table:table-cell table:style-name="Price" '
        'office:value-type="float" office:value="7"><text:p>7.00</text:p></table:table-cell>'
        "</table:table-row>"
    )
    price_style = (
        '<number:number-style style:name="N2"><number:number number:decimal-places="2" '
        'number:min-integer-digits="1"/></number:number-style>'
        '<style:style style:name="Price" style:family="table-cell" style:data-style-name="N2"/>'
    )
    seed_bytes(fake_client, PATH, odf_package(".odt", _table(row), automatic_styles=price_style))

    run_tool(tool, **arguments)

    content = stored_bytes(fake_client, output)
    assert _table_texts(content) == [[["250", "7.00"]]]
    cells = find_all(part_xml(content, "content.xml"), "//table:table-cell")
    style, value_type = odf_name("table:style-name"), odf_name("office:value-type")
    assert [dict(cell.attrib) for cell in cells] == [
        {style: "Price", value_type: "string"},
        {style: "Price", value_type: "float", odf_name("office:value"): "7"},
    ]


# ---- comment ----


@pytest.mark.parametrize(
    ("author", "expected_author"),
    [({}, "EpicStaff agent"), ({"author": "Ann"}, "Ann")],
    ids=["default-author", "given-author"],
)
def test_comment_is_anchored_on_the_text_and_changes_nothing_else(
    patched_storage, fake_client, author, expected_author
):
    paragraph = (
        '<text:p>The to<text:span text:style-name="Bold">tal amo</text:span>'
        '<text:span text:style-name="Italic">unt is 100</text:span></text:p>'
    )
    seed_bytes(fake_client, PATH, _document_with(paragraph))

    run_tool(
        "writer_comment_tool",
        file_path=PATH,
        text="total amount",
        comment="Check it\nand tell me",
        **author,
    )

    content = stored_bytes(fake_client, PATH)
    (annotation,) = find_all(part_xml(content, "content.xml"), "//office:annotation")
    assert annotation.findtext(odf_name("dc:creator")) == expected_author
    assert datetime.fromisoformat(annotation.findtext(odf_name("dc:date")))
    assert [visible_text(line) for line in find_all(annotation, "text:p")] == [
        "Check it",
        "and tell me",
    ]

    commented = _paragraph_in(content)
    assert visible_text(commented, comment_marks=True) == "The [total amount] is 100"
    assert segments(commented) == [
        ("The to", ""),
        ("tal amo", "Bold"),
        ("unt is 100", "Italic"),
    ]
    assert list(snapshot(fake_client)) == [PATH]


CAPTION = (
    '<text:p>Figure <text:sequence text:name="Figure" text:formula="ooow:Figure+1" '
    'style:num-format="1">1</text:sequence>: Sales</text:p>'
)
FIELD_IN_A_FIELD = (
    '<text:p>On <text:meta-field xml:id="m1">day <text:date text:date-value="2026-12-28">'
    "28 December</text:date></text:meta-field> or later</text:p>"
)


@pytest.mark.parametrize(
    ("paragraph", "text", "expected"),
    [
        (_date("28 December"), "28 December", "On [28 December]"),
        (CAPTION, "Figure 1", "[Figure 1]: Sales"),
        (CAPTION, "1: Sales", "Figure [1: Sales]"),
        (_reference("Chapter 2"), "See Chapter", "[See Chapter 2]"),
        (_reference("Chapter 2"), "apt", "See [Chapter 2]"),
        (FIELD_IN_A_FIELD, "28 December or", "On [day 28 December or] later"),
    ],
    ids=["whole-field", "ends-in", "starts-in", "ends-in-the-middle", "inside", "field-in-a-field"],
)
def test_a_comment_on_a_field_goes_around_the_whole_field(
    patched_storage, fake_client, paragraph, text, expected
):
    """LibreOffice drops the marks of a comment that are inside a field."""
    seed_bytes(fake_client, PATH, _document_with(paragraph))

    run_tool("writer_comment_tool", file_path=PATH, text=text, comment="Check it")

    commented = _paragraph_in(stored_bytes(fake_client, PATH))
    assert visible_text(commented, comment_marks=True) == expected
    marks = find_all(commented, ".//office:annotation | .//office:annotation-end")
    assert [mark.getparent() for mark in marks] == [commented] * 2


def test_every_comment_gets_a_name_of_its_own(patched_storage, fake_client):
    # A name the tool could give, left from an earlier comment.
    earlier = f"{_comment('Seen', author='Bob', name='EpicStaff2')}zero{_comment_end('EpicStaff2')}"
    seed_bytes(fake_client, PATH, _document_with(f"<text:p>{earlier} one two</text:p>"))

    for text in ("one", "two"):
        run_tool("writer_comment_tool", file_path=PATH, text=text, comment="Check it")

    content = stored_bytes(fake_client, PATH)
    root = part_xml(content, "content.xml")
    names = find_all(root, "//office:annotation/@office:name")
    assert len(set(names)) == 3
    assert find_all(root, "//office:annotation-end/@office:name") == names
    assert visible_text(_paragraph_in(content), comment_marks=True) == "[zero] [one] [two]"
