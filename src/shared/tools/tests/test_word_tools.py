"""The five Word tools: what an agent reads from a .docx file and what a tool stores in it.

Rules every Office tool shares (limits, damaged files, storage refusals) are in
test_office_files.py.
"""

import re
import time

import docx
import pytest
from docx.oxml.ns import qn
from docx.shared import Pt
from office_samples import (
    add_runs,
    docx_bytes,
    edit_zip,
    list_items,
    open_docx,
    paragraph_texts,
    run_tool,
    seed_bytes,
    segments,
    snapshot,
    stored_bytes,
    table_texts,
    tracked_deletion,
    tracked_insertion,
    word_xml,
)

PATH = "docs/report.docx"
TEMPLATE = "docs/template.docx"
OUTPUT = "docs/filled.docx"


def _blocks(text: str) -> dict[int, str]:
    """The numbered blocks of the read tool's answer: number -> text."""
    parts = re.split(r"^\[(\d+)\] ?", text, flags=re.MULTILINE)
    return {
        int(number): block.strip()
        for number, block in zip(parts[1::2], parts[2::2], strict=True)
    }


# ---- read ----


def _document_with_every_kind_of_content():
    document = docx.Document()
    document.add_heading("Report", level=1)
    intro = document.add_paragraph("Intro text")
    document.add_paragraph("")
    document.add_paragraph("apple", style="List Bullet")
    document.add_paragraph("first", style="List Number")
    document.add_paragraph("second", style="List Number")
    price = document.add_paragraph("Total is ")
    price._p.append(tracked_deletion("90"))
    price._p.append(tracked_insertion("100"))
    link = document.add_paragraph("See ")
    link._p.append(
        word_xml('<w:hyperlink w:anchor="top"><w:r><w:t>our site</w:t></w:r></w:hyperlink>')
    )
    client = document.add_paragraph("Client: ")
    client._p.append(
        word_xml("<w:sdt><w:sdtContent><w:r><w:t>ACME</w:t></w:r></w:sdtContent></w:sdt>")
    )
    document.element.body.insert_element_before(
        word_xml(
            "<w:sdt><w:sdtContent><w:p><w:r><w:t>Inside a control</w:t></w:r></w:p>"
            "</w:sdtContent></w:sdt>"
        ),
        "w:sectPr",
    )
    document.add_heading("Prices", level=2)
    table = document.add_table(rows=2, cols=2)
    for cell, text in zip(
        [*table.rows[0].cells, *table.rows[1].cells],
        ["Item", "Price", "Desk | chair", "100"],
        strict=True,
    ):
        cell.text = text
    document.add_paragraph("The end")
    document.sections[0].header.paragraphs[0].text = "Page header"
    document.sections[0].footer.paragraphs[0].text = "Page footer"
    document.add_comment(intro.runs, text="Check this", author="Ann")
    return document


def test_read_shows_every_kind_of_content_in_document_order(patched_storage, fake_client):
    seed_bytes(fake_client, PATH, docx_bytes(_document_with_every_kind_of_content()))

    text = run_tool("word_read_tool", file_path=PATH)

    body, headers_title, _ = text.partition("Headers and footers:")
    blocks = _blocks(body.partition("Comments:")[0])
    link = blocks.pop(7)
    table = blocks.pop(11)
    assert blocks == {
        1: "# Report",
        2: "Intro text",
        3: "- apple",
        4: "1. first",
        5: "1. second",
        6: "Total is 100",
        8: "Client: ACME",
        9: "Inside a control",
        10: "## Prices",
        12: "The end",
    }
    assert link.startswith("See ")
    assert "our site" in link
    rows = [
        [cell.strip() for cell in re.split(r"(?<!\\)\|", line.strip())[1:-1]]
        for line in table.splitlines()
    ]
    assert rows[0] == ["Item", "Price"]
    assert all(re.fullmatch(r":?-+:?", cell) for cell in rows[1])
    assert rows[2:] == [[r"Desk \| chair", "100"]]

    after_the_body = text[text.index("The end") :]
    assert headers_title in after_the_body
    assert "Page header" in after_the_body
    assert "Page footer" in after_the_body
    comments = after_the_body[after_the_body.index("Comments:") :]
    assert '- Ann on "Intro text": Check this' in comments


def test_read_pages_through_a_long_document(patched_storage, fake_client):
    document = docx.Document()
    for number in range(1, 451):
        document.add_paragraph(f"paragraph {number}")
    seed_bytes(fake_client, PATH, docx_bytes(document))

    first = run_tool("word_read_tool", file_path=PATH)
    middle = run_tool("word_read_tool", file_path=PATH, offset=201, limit=100)
    last = run_tool("word_read_tool", file_path=PATH, offset=301)

    assert re.findall(r"^\[(\d+)\] paragraph \1$", first, re.M) == [str(n) for n in range(1, 201)]
    assert "Showing blocks 1-200 of 450. Pass offset=201 to read on." in first
    assert re.findall(r"^\[(\d+)\] ", middle, re.M) == [str(n) for n in range(201, 301)]
    assert "Showing blocks 201-300 of 450. Pass offset=301 to read on." in middle
    assert re.findall(r"^\[(\d+)\] ", last, re.M) == [str(n) for n in range(301, 451)]
    assert "Pass offset=" not in last


def test_read_stops_at_the_character_cap_and_the_named_offset_continues(
    patched_storage, fake_client
):
    document = docx.Document()
    for number in range(1, 41):
        document.add_paragraph(f"{number}:" + "x" * 1000)
    seed_bytes(fake_client, PATH, docx_bytes(document))

    seen: list[str] = []
    offset = 1
    for _ in range(3):
        text = run_tool("word_read_tool", file_path=PATH, offset=offset)
        # A little room above the cap for the line that names the next offset.
        assert len(text) <= 30_200
        seen += re.findall(r"^\[\d+\] (\d+):x{1000}$", text, re.M)
        following = re.search(r"Pass offset=(\d+)", text)
        if following is None:
            break
        offset = int(following[1])

    assert seen == [str(number) for number in range(1, 41)]


def test_read_answers_for_a_document_full_of_comment_ranges_that_never_close(
    patched_storage, fake_client
):
    document = docx.Document()
    intro = document.add_paragraph("Intro text")
    document.add_comment(intro.runs, text="Check this", author="Ann")
    markup = "".join(f'<w:commentRangeStart w:id="{number}"/>' for number in range(100, 20_100))
    markup += "<w:p><w:r><w:t>x</w:t></w:r></w:p>" * 20_000
    content = edit_zip(
        docx_bytes(document),
        {"word/document.xml": lambda xml: xml.replace("<w:sectPr", markup + "<w:sectPr", 1)},
    )
    seed_bytes(fake_client, PATH, content)

    started = time.process_time()
    text = run_tool("word_read_tool", file_path=PATH, offset=20_000)

    assert '- Ann on "Intro text": Check this' in text
    # Far above what the call needs; without a limit it takes over a minute.
    assert time.process_time() - started < 20


# ---- write ----

MARKDOWN = """\
# Quarterly report

## Prices

Plain **bold** and *italic* words, see [our site](https://example.com/prices).

- apple
  - green apple
- pear

| Item | Price |
|---|---|
| Desk | 100 |

First page
---
Last page
"""


def test_write_create_makes_a_real_word_document(patched_storage, fake_client):
    run_tool("word_write_tool", file_path=PATH, content=MARKDOWN)

    document = open_docx(fake_client, PATH)
    paragraphs = {paragraph.text: paragraph for paragraph in document.paragraphs}
    assert paragraphs["Quarterly report"].style.name == "Heading 1"
    assert paragraphs["Prices"].style.name == "Heading 2"

    sentence = paragraphs["Plain bold and italic words, see our site."]
    formats = dict(segments(sentence))
    assert (formats["bold"], formats["italic"]) == ("b", "i")
    assert formats["Plain "] == ""
    assert [(link.text, link.address) for link in sentence.hyperlinks] == [
        ("our site", "https://example.com/prices")
    ]

    items = list_items(document)
    assert [(text, number_format) for text, number_format, _, _ in items] == [
        ("apple", "bullet"),
        ("green apple", "bullet"),
        ("pear", "bullet"),
    ]
    apple, green_apple, pear = (indent for _, _, _, indent in items)
    assert green_apple > apple == pear

    assert [table_texts(table) for table in document.tables] == [
        [["Item", "Price"], ["Desk", "100"]]
    ]

    page_break = document.element.body.xpath(
        './/w:br[@w:type="page"] | .//w:pageBreakBefore'
    )
    assert len(page_break) == 1
    assert page_break[0].xpath("preceding::w:t")[-1].text == "First page"
    assert page_break[0].xpath("following::w:t")[0].text == "Last page"


@pytest.mark.parametrize(
    "address",
    [
        "http://example.com/a",
        "https://example.com/a",
        "mailto:ann@example.com",
        "tel:+380441234567",
    ],
)
def test_write_makes_a_link_for_a_web_mail_or_phone_address(patched_storage, fake_client, address):
    run_tool("word_write_tool", file_path=PATH, content=f"See [the page]({address}).")

    (paragraph,) = open_docx(fake_client, PATH).paragraphs
    assert [(link.text, link.address) for link in paragraph.hyperlinks] == [("the page", address)]


@pytest.mark.parametrize(
    "address",
    [
        "//server/share",
        "smb://server/share",
        "ms-word:https://evil.example/a.docx",
        "search-ms:query=invoice",
    ],
)
def test_write_shows_any_other_address_as_plain_text(patched_storage, fake_client, address):
    run_tool("word_write_tool", file_path=PATH, content=f"See [the page]({address}).")

    document = open_docx(fake_client, PATH)
    (paragraph,) = document.paragraphs
    assert "the page" in paragraph.text
    assert address in paragraph.text
    assert paragraph.hyperlinks == []
    assert [part.target_ref for part in document.part.rels.values() if part.is_external] == []


def test_every_written_numbered_list_starts_at_one(patched_storage, fake_client):
    run_tool(
        "word_write_tool",
        file_path=PATH,
        content="1. one\n2. two\n   1. inner\n3. three\n\nBetween\n\n1. alpha\n2. beta\n",
    )
    run_tool("word_write_tool", file_path=PATH, content="1. appended\n2. last\n", mode="append")

    items = list_items(open_docx(fake_client, PATH))
    assert {text: (number_format, number) for text, number_format, number, _ in items} == {
        "one": ("decimal", 1),
        "two": ("decimal", 2),
        "inner": ("decimal", 1),
        "three": ("decimal", 3),
        "alpha": ("decimal", 1),
        "beta": ("decimal", 2),
        "appended": ("decimal", 1),
        "last": ("decimal", 2),
    }


def _existing_document() -> bytes:
    document = docx.Document()
    add_runs(document.add_paragraph(), ("Kept ", ""), ("bold", "b"))
    return docx_bytes(document)


def test_write_create_refuses_an_existing_file(patched_storage, fake_client):
    original = seed_bytes(fake_client, PATH, _existing_document())

    text = run_tool("word_write_tool", file_path=PATH, content="New", mode="create")

    assert "already exists" in text
    assert stored_bytes(fake_client, PATH) == original


def test_write_append_adds_after_what_was_there(patched_storage, fake_client):
    seed_bytes(fake_client, PATH, _existing_document())

    run_tool("word_write_tool", file_path=PATH, content="# Added\n\nNew text", mode="append")

    document = open_docx(fake_client, PATH)
    assert [text for text in paragraph_texts(document) if text] == [
        "Kept bold",
        "Added",
        "New text",
    ]
    assert segments(document.paragraphs[0]) == [("Kept ", ""), ("bold", "b")]


def test_write_appends_a_table_to_a_document_without_section_settings(
    patched_storage, fake_client
):
    document = docx.Document()
    document.add_paragraph("Kept")
    document.element.body.remove(document.element.body.sectPr)
    seed_bytes(fake_client, PATH, docx_bytes(document))

    run_tool(
        "word_write_tool", file_path=PATH, content="| a | b |\n|---|---|\n| 1 | 2 |", mode="append"
    )

    document = open_docx(fake_client, PATH)
    assert document.paragraphs[0].text == "Kept"
    assert [table_texts(table) for table in document.tables] == [[["a", "b"], ["1", "2"]]]


def test_write_replace_overwrites_the_file(patched_storage, fake_client):
    seed_bytes(fake_client, PATH, _existing_document())

    run_tool("word_write_tool", file_path=PATH, content="New text", mode="replace")

    assert [text for text in paragraph_texts(open_docx(fake_client, PATH)) if text] == ["New text"]


def test_append_to_a_document_without_list_styles_adds_readable_items(
    patched_storage, fake_client
):
    document = docx.Document()
    document.add_paragraph("Kept")
    for style in [style for style in document.styles if style.name.startswith("List")]:
        style.delete()
    seed_bytes(fake_client, PATH, docx_bytes(document))

    run_tool("word_write_tool", file_path=PATH, content="- apple\n\n1. first\n", mode="append")

    written = open_docx(fake_client, PATH)
    kept, apple, first = [paragraph for paragraph in written.paragraphs if paragraph.text]
    assert kept.text == "Kept"
    assert re.fullmatch(r"[^\w\s]\s+apple", apple.text)
    assert re.fullmatch(r"1\S?\s+first", first.text)
    assert {apple.style.name, first.style.name} == {"Normal"}


# ---- edit ----


def _body_paragraph(document):
    return document.paragraphs[0] if document.paragraphs else document.add_paragraph()


def _table_paragraph(document):
    table = document.tables[0] if document.tables else document.add_table(rows=1, cols=1)
    return table.cell(0, 0).paragraphs[0]


def _header_paragraph(document):
    return document.sections[0].header.paragraphs[0]


def _footer_paragraph(document):
    return document.sections[0].footer.paragraphs[0]


PLACES = pytest.mark.parametrize(
    "place",
    [_body_paragraph, _table_paragraph, _header_paragraph, _footer_paragraph],
    ids=["body", "table", "header", "footer"],
)


@PLACES
def test_edit_replaces_text_split_over_runs_and_keeps_the_other_formatting(
    patched_storage, fake_client, place
):
    document = docx.Document()
    add_runs(place(document), ("Dear ", ""), ("Cli", "b"), ("ent, wel", "i"), ("come home", ""))
    seed_bytes(fake_client, PATH, docx_bytes(document))

    run_tool("word_edit_tool", file_path=PATH, old_text="Client", new_text="Partner")

    assert segments(place(open_docx(fake_client, PATH))) == [
        ("Dear ", ""),
        ("Partner", "b"),
        (", wel", "i"),
        ("come home", ""),
    ]


def _document_with_repeated_text() -> bytes:
    document = docx.Document()
    document.add_paragraph("draft one, draft two")
    document.add_table(rows=1, cols=1).cell(0, 0).text = "draft three"
    return docx_bytes(document)


@pytest.mark.parametrize(
    ("searched", "expected"), [("missing", "not found"), ("draft", "found 3 times")]
)
@pytest.mark.parametrize(
    ("tool", "text_argument", "arguments"),
    [
        ("word_edit_tool", "old_text", {"new_text": "final"}),
        ("word_comment_tool", "text", {"comment": "Check it"}),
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
        "word_edit_tool", file_path=PATH, old_text="draft", new_text="final", replace_all=True
    )

    document = open_docx(fake_client, PATH)
    assert document.paragraphs[0].text == "final one, final two"
    assert table_texts(document.tables[0]) == [["final three"]]


def test_edit_refuses_to_replace_over_ten_thousand_matches(patched_storage, fake_client):
    document = docx.Document()
    document.add_paragraph("draft " * 10_001)
    original = seed_bytes(fake_client, PATH, docx_bytes(document))

    text = run_tool(
        "word_edit_tool", file_path=PATH, old_text="draft", new_text="final", replace_all=True
    )

    assert "10,000" in text
    assert stored_bytes(fake_client, PATH) == original


def test_edit_neither_matches_nor_changes_a_tracked_deletion(patched_storage, fake_client):
    document = docx.Document()
    paragraph = document.add_paragraph("Price: 90 EUR ")
    paragraph._p.append(tracked_deletion("90 EUR, discount"))
    seed_bytes(fake_client, PATH, docx_bytes(document))

    run_tool("word_edit_tool", file_path=PATH, old_text="90 EUR", new_text="100 EUR")
    text = run_tool("word_edit_tool", file_path=PATH, old_text="discount", new_text="bonus")

    edited = open_docx(fake_client, PATH).paragraphs[0]
    assert edited.text.strip() == "Price: 100 EUR"
    assert [deleted.text for deleted in edited._p.xpath("w:del/w:r/w:delText")] == [
        "90 EUR, discount"
    ]
    assert "not found" in text


# ---- text that Word writes itself ----

WORD_FILL_CLIENT = {
    "template_path": PATH,
    "output_path": OUTPUT,
    "values": [{"name": "client", "value": "ACME"}, {"name": "city", "value": "Paris"}],
}


def _bound_control(text: str, document_property: str):
    """A content control that shows a document property, such as the title."""
    return word_xml(
        "<w:sdt><w:sdtPr><w:dataBinding "
        f'w:xpath="/ns1:coreProperties[1]/ns0:{document_property}[1]" '
        'w:storeItemID="{6C3C8BC8-F283-45AE-878A-BAB7291924A1}"/><w:text/></w:sdtPr>'
        f"<w:sdtContent><w:r><w:t>{text}</w:t></w:r></w:sdtContent></w:sdt>"
    )


@pytest.mark.parametrize(
    ("tool", "arguments", "output"),
    [
        (
            "word_edit_tool",
            {"file_path": PATH, "old_text": "{{client}}", "new_text": "ACME"},
            PATH,
        ),
        ("word_fill_template_tool", WORD_FILL_CLIENT, OUTPUT),
    ],
    ids=["edit", "fill"],
)
def test_changing_a_control_bound_to_a_property_removes_its_binding(
    patched_storage, fake_client, tool, arguments, output
):
    document = docx.Document()
    document.add_paragraph()._p.append(_bound_control("{{client}}", "title"))
    document.add_paragraph()._p.append(_bound_control("Ann", "creator"))
    seed_bytes(fake_client, PATH, docx_bytes(document))

    run_tool(tool, **arguments)

    controls = open_docx(fake_client, output).element.body.iter(qn("w:sdt"))
    assert [
        (
            "".join(text.text for text in control.iter(qn("w:t"))),
            len(list(control.iter(qn("w:dataBinding")))),
        )
        for control in controls
    ] == [("ACME", 0), ("Ann", 1)]


def _field_mark(kind: str) -> str:
    return f'<w:r><w:fldChar w:fldCharType="{kind}"/></w:r>'


FIELD_START = (
    f"{_field_mark('begin')}<w:r><w:instrText>DATE</w:instrText></w:r>{_field_mark('separate')}"
)


def _paragraph_with_a_field(result: str) -> list[str]:
    return [f"<w:p>{FIELD_START}<w:r><w:t>{result}</w:t></w:r>{_field_mark('end')}</w:p>"]


def _paragraph_with_a_simple_field(result: str) -> list[str]:
    return [
        f'<w:p><w:fldSimple w:instr="DATE"><w:r><w:t>{result}</w:t></w:r></w:fldSimple></w:p>'
    ]


def _paragraphs_inside_one_field(result: str) -> list[str]:
    """Like a table of contents: the paragraph with the text has no field mark itself."""
    return [
        f"<w:p>{FIELD_START}</w:p>",
        f"<w:p><w:r><w:t>{result}</w:t></w:r></w:p>",
        f"<w:p>{_field_mark('end')}</w:p>",
    ]


FIELDS = pytest.mark.parametrize(
    "field",
    [_paragraph_with_a_field, _paragraph_with_a_simple_field, _paragraphs_inside_one_field],
    ids=["one-paragraph", "simple", "several-paragraphs"],
)


def _document_with(paragraphs: list[str]) -> bytes:
    document = docx.Document()
    for paragraph in paragraphs:
        document.element.body.insert_element_before(word_xml(paragraph), "w:sectPr")
    document.add_paragraph("In {{city}}")
    return docx_bytes(document)


@FIELDS
def test_edit_refuses_text_that_a_field_writes(patched_storage, fake_client, field):
    original = seed_bytes(fake_client, PATH, _document_with(field("28 December")))

    text = run_tool("word_edit_tool", file_path=PATH, old_text="December", new_text="May")

    assert "field" in text
    assert stored_bytes(fake_client, PATH) == original


@FIELDS
def test_fill_leaves_a_placeholder_that_a_field_writes(patched_storage, fake_client, field):
    seed_bytes(fake_client, PATH, _document_with(field("{{client}}")))

    text = run_tool("word_fill_template_tool", **WORD_FILL_CLIENT)

    shown = [element.text for element in open_docx(fake_client, OUTPUT).element.xpath("//w:t")]
    assert "".join(shown) == "{{client}}In Paris"
    assert re.search(r"Not filled: client(?!,|\w)", text)


# ---- fill a template ----


@PLACES
def test_fill_replaces_placeholders_split_over_runs(patched_storage, fake_client, place):
    document = docx.Document()
    add_runs(place(document), ("Dear ", ""), ("{{cli", "b"), ("ent}}", "b"), (" in {{ city }}", ""))
    # Word puts such marks between the runs of one word.
    place(document)._p.xpath("w:r")[1].addnext(word_xml('<w:proofErr w:type="spellStart"/>'))
    template = seed_bytes(fake_client, TEMPLATE, docx_bytes(document))

    text = run_tool(
        "word_fill_template_tool",
        template_path=TEMPLATE,
        output_path=OUTPUT,
        values=[{"name": "client", "value": "ACME"}, {"name": "city", "value": "Paris"}],
    )

    assert segments(place(open_docx(fake_client, OUTPUT))) == [
        ("Dear ", ""),
        ("ACME", "b"),
        (" in Paris", ""),
    ]
    assert "Not filled" not in text
    assert "Not in the template" not in text
    assert stored_bytes(fake_client, TEMPLATE) == template


@pytest.mark.parametrize(
    "rows", [[["Desk", "100"], ["Lamp", "20"]], []], ids=["two-items", "no-items"]
)
def test_fill_repeats_a_table_row_once_per_item(patched_storage, fake_client, rows):
    document = docx.Document()
    table = document.add_table(rows=3, cols=2)
    for row, texts in zip(
        table.rows,
        [["Item", "Price"], ["{{items.title}}", "{{items.price}}"], ["Total", "{{total}}"]],
        strict=True,
    ):
        for cell, cell_text in zip(row.cells, texts, strict=True):
            cell.text = cell_text
    table.cell(1, 0).paragraphs[0].runs[0].bold = True
    table.rows[1].height = Pt(33)
    seed_bytes(fake_client, TEMPLATE, docx_bytes(document))

    run_tool(
        "word_fill_template_tool",
        template_path=TEMPLATE,
        output_path=OUTPUT,
        values=[{"name": "total", "value": "120"}],
        tables=[{"name": "items", "columns": ["title", "price"], "rows": rows}],
    )

    filled = open_docx(fake_client, OUTPUT).tables[0]
    assert table_texts(filled) == [["Item", "Price"], *rows, ["Total", "120"]]
    item_rows = filled.rows[1:-1] if rows else []
    assert [
        (row.height, segments(row.cells[0].paragraphs[0]), segments(row.cells[1].paragraphs[0]))
        for row in item_rows
    ] == [(Pt(33), [(title, "b")], [(price, "")]) for title, price in rows]


def test_fill_keeps_placeholders_in_values_literal_and_reports_the_leftovers(
    patched_storage, fake_client
):
    document = docx.Document()
    document.add_paragraph("{{client}} in {{city}}, {{fax}} or {{phone}}")
    document.add_table(rows=1, cols=1).cell(0, 0).text = "{{items.title}}"
    seed_bytes(fake_client, TEMPLATE, docx_bytes(document))

    text = run_tool(
        "word_fill_template_tool",
        template_path=TEMPLATE,
        output_path=OUTPUT,
        values=[
            {"name": "client", "value": "{{city}}"},
            {"name": "city", "value": "{{client}}"},
        ],
        tables=[{"name": "items", "columns": ["title"], "rows": [["{{city}}"]]}],
    )

    filled = open_docx(fake_client, OUTPUT)
    assert paragraph_texts(filled) == ["{{city}} in {{client}}, {{fax}} or {{phone}}"]
    assert table_texts(filled.tables[0]) == [["{{city}}"]]
    assert re.search(r"Not filled: fax, phone(?!,|\w)", text)


def test_fill_refuses_a_wrong_table_column_when_another_one_has_no_value(
    patched_storage, fake_client
):
    document = docx.Document()
    document.add_table(rows=1, cols=1).cell(0, 0).text = "{{items.title}} {{items.price}}"
    seed_bytes(fake_client, TEMPLATE, docx_bytes(document))
    before = snapshot(fake_client)

    text = run_tool(
        "word_fill_template_tool",
        template_path=TEMPLATE,
        output_path=OUTPUT,
        values=[],
        tables=[{"name": "items", "columns": ["title", "cost"], "rows": [["Desk", "100"]]}],
    )

    assert text.startswith("Nothing was written")
    assert re.search(r"with the name items\.cost(?!,|\w)", text)
    assert re.search(r"Still without a value: items\.price(?!,|\w)", text)
    assert snapshot(fake_client) == before


# ---- comment ----


@pytest.mark.parametrize(
    ("author", "expected_author"),
    [({}, "EpicStaff agent"), ({"author": None}, "EpicStaff agent"), ({"author": "Ann"}, "Ann")],
    ids=["default-author", "null-author", "given-author"],
)
def test_comment_is_anchored_on_the_text_and_changes_nothing_else(
    patched_storage, fake_client, author, expected_author
):
    document = docx.Document()
    document.add_paragraph("Summary")
    runs = [("The to", ""), ("tal amo", "b"), ("unt is 100", "i")]
    add_runs(document.add_paragraph(), *runs)
    seed_bytes(fake_client, PATH, docx_bytes(document))

    run_tool(
        "word_comment_tool", file_path=PATH, text="total amount", comment="Check it", **author
    )

    commented = open_docx(fake_client, PATH)
    (comment,) = commented.comments
    assert (comment.text, comment.author) == ("Check it", expected_author)

    anchored = ""
    is_inside = False
    for element in commented.element.body.iter():
        if element.tag in (qn("w:commentRangeStart"), qn("w:commentRangeEnd")):
            assert element.get(qn("w:id")) == str(comment.comment_id)
            is_inside = element.tag == qn("w:commentRangeStart")
        elif is_inside and element.tag == qn("w:t"):
            anchored += element.text
    assert anchored == "total amount"
    assert commented.element.body.xpath("//w:commentReference/@w:id") == [str(comment.comment_id)]

    assert paragraph_texts(commented) == ["Summary", "The total amount is 100"]
    assert segments(commented.paragraphs[1]) == runs
    assert list(snapshot(fake_client)) == [PATH]
