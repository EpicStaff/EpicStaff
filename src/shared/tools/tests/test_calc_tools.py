"""The three LibreOffice Calc tools: what an agent reads from a spreadsheet and what a tool
stores in it.

Rules all LibreOffice tools share (limits, damaged files, untouched parts) are in
test_opendocument_files.py, the translation of formulas is in test_calc_formulas.py.
"""

import io
import re
import time
import zipfile
from datetime import datetime

import pytest
from lxml import etree
from office_samples import edit_zip, run_tool, seed_bytes, snapshot, stored_bytes
from opendocument_samples import ODF_NAMESPACES, part_xml, styles_xml
from spreadsheet_samples import (
    BOLD,
    MAX_ROWS,
    Markup,
    StoredSheet,
    cell,
    cell_style,
    covered,
    frozen_rows,
    header_rows,
    is_bold,
    number_format,
    row,
    sheet,
    sheet_names,
    shown_text,
    spreadsheet,
    view_settings,
)

PATH = "sheets/book.ods"
TEMPLATE = "sheets/template.ods"
OUTPUT = "sheets/filled.ods"

DAY = datetime(2026, 12, 28)
ANNOTATION = (
    "<office:annotation><dc:creator>Ann</dc:creator><dc:date>2026-12-28T10:00:00</dc:date>"
    "<text:p>Is this right?</text:p></office:annotation>"
)


def _has_number(text: str, number: int) -> bool:
    """Tell if the number stands on its own in the text, so not as the 3 of `A3`."""
    return re.search(rf"(?<![\w.]){number}(?!\w)", text) is not None


def _stored_sheet(fake_client, name: str = "Data", path: str = PATH) -> StoredSheet:
    return StoredSheet(stored_bytes(fake_client, path), name)


def _part_size(content: bytes, name: str) -> int:
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        return archive.getinfo(name).file_size


# ---- read ----


def _sales_spreadsheet() -> bytes:
    return spreadsheet(
        sheet(
            "Sales",
            header_rows(row("Item", "Day", "Sold at", "Total")),
            row(
                "Big\ndesk",
                cell(DAY, shown="28.12.26"),
                cell(datetime(2026, 12, 28, 14, 30), shown="28.12.26 14:30"),
                cell(200, formula="of:=100*2"),
            ),
            row(),
            row("Lamp\tred", 7, cell(12.5, shown="13"), cell(formula="of:=SUM([.D1:.D2])")),
        ),
        sheet("Costs", row("Rent", 900)),
    )


def test_read_shows_sheets_values_dates_and_formulas(patched_storage, fake_client):
    seed_bytes(fake_client, PATH, _sales_spreadsheet())

    lines = run_tool("calc_read_tool", file_path=PATH).splitlines()

    assert lines[0] == "Sheets: Sales, Costs"
    first_row = lines.index("1\tItem\tDay\tSold at\tTotal")
    # The empty cells that fill a row up to the last column get no letters.
    assert lines[first_row - 1].split("\t")[-4:] == ["A", "B", "C", "D"]
    assert [line for line in lines if re.match(r"\d+\t", line)] == [
        "1\tItem\tDay\tSold at\tTotal",
        "2\tBig desk\t2026-12-28\t2026-12-28 14:30:00\t200 (=100*2)",
        "4\tLamp red\t7\t12.5\t=SUM(D1:D2) (not calculated)",
    ]


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        (cell(0.25, "percentage", shown="25.00%"), "0.25"),
        (
            cell(12.5, "currency", shown="€12.50", attributes='office:currency="EUR"'),
            "12.5",
        ),
        # LibreOffice stores this fraction for a time of 14:30.
        (cell("PT14H30M00.00000288S", "time", shown="14:30"), "14:30:00"),
        # A calculated 14:30.
        (cell("2026-12-28T14:29:59.999999999", "date", shown="14:30"), "2026-12-28 14:30:00"),
        (cell(True, shown="yes"), "TRUE"),
        (cell(False, shown="no"), "FALSE"),
        (
            cell(
                "",
                before=ANNOTATION,
                after="<text:p>Big <text:span>oak</text:span> "
                '<text:a xlink:href="https://example.com">desk</text:a></text:p>',
                shown="Our",
            ),
            "Our Big oak desk",
        ),
        # LibreOffice Calc saves double spaces as they are, unlike Writer.
        (cell("", after='<text:p>c<text:s text:c="2"/>d</text:p>', shown="a  b"), "a  b c  d"),
        (cell("yes", formula='of:=IF(1>0;"yes";"no")'), 'yes (=IF(1>0,"yes","no"))'),
        (cell(0.5, "percentage", formula="of:=1/2", shown="50%"), "0.5 (=1/2)"),
    ],
    ids=[
        "percent",
        "currency",
        "time",
        "calculated-date-and-time",
        "true",
        "false",
        "text-with-markup-and-a-comment",
        "text-with-double-spaces",
        "text-formula",
        "percent-formula",
    ],
)
def test_read_shows_the_stored_value_and_not_the_displayed_one(
    patched_storage, fake_client, stored, expected
):
    seed_bytes(fake_client, PATH, spreadsheet(sheet("Data", row(stored))))

    assert f"1\t{expected}" in run_tool("calc_read_tool", file_path=PATH).splitlines()


@pytest.mark.parametrize(
    ("arguments", "letters", "rows"),
    [
        ({"sheet": "Costs"}, ["A", "B"], ["1\tRent\t900"]),
        (
            {"cell_range": "B2:C4"},
            ["B", "C"],
            ["2\t2026-12-28\t2026-12-28 14:30:00", "4\t7\t12.5"],
        ),
    ],
    ids=["another-sheet", "a-range"],
)
def test_read_shows_only_the_asked_sheet_or_range(
    patched_storage, fake_client, arguments, letters, rows
):
    seed_bytes(fake_client, PATH, _sales_spreadsheet())

    lines = run_tool("calc_read_tool", file_path=PATH, **arguments).splitlines()

    assert [line for line in lines if re.match(r"\d+\t", line)] == rows
    assert lines[lines.index(rows[0]) - 1].split("\t")[-2:] == letters


@pytest.mark.parametrize(
    ("cell_range", "expected"),
    [
        ("C3", "C3 of sheet 'Data' is empty."),
        ("2:4", "2:4 of sheet 'Data' is empty."),
        ("C:D", "C:D of sheet 'Data' is empty."),
        (None, "Sheet 'Data' is empty."),
    ],
)
def test_read_says_what_is_empty(patched_storage, fake_client, cell_range, expected):
    seed_bytes(fake_client, PATH, spreadsheet(sheet("Data")))

    text = run_tool("calc_read_tool", file_path=PATH, cell_range=cell_range)

    assert text.splitlines()[-1] == expected


# What LibreOffice stores for a formula or a link that reads another file.
COPY_NAME = "'file:///costs.fods'#Costs"
COPY_OF_A_SHEET = (
    f'<table:table table:name="{COPY_NAME}" table:print="false" table:style-name="ta_extref">'
    '<table:table-source xlink:type="simple" xlink:href="../../costs.fods" '
    'table:table-name="Costs" table:mode="copy-results-only"/><table:table-column/>'
    '<table:table-row><table:table-cell office:value-type="float" office:value="12">'
    "<text:p>12</text:p></table:table-cell></table:table-row><table:table-row><table:table-cell "
    'office:value-type="string"><text:p>{{client}}, {{fax}}</text:p></table:table-cell>'
    "</table:table-row></table:table>"
)
DDE_LINK = (
    '<table:dde-links><table:dde-link><office:dde-source office:dde-application="soffice" '
    'office:dde-topic="/home/ann/costs.ods" office:dde-item="Costs.A1:A1"/>'
    '<table:table table:name="Costs"><table:table-column/>'
    f"<table:table-row>{cell('copy')}</table:table-row></table:table>"
    "</table:dde-link></table:dde-links>"
)


@pytest.mark.parametrize(
    ("copy", "name"), [(COPY_OF_A_SHEET, COPY_NAME), (DDE_LINK, "Costs")], ids=["file", "dde"]
)
def test_read_lists_no_copy_of_a_sheet_of_another_file(patched_storage, fake_client, copy, name):
    seed_bytes(fake_client, PATH, spreadsheet(sheet("Data", row("own")), copy))

    lines = run_tool("calc_read_tool", file_path=PATH).splitlines()
    refusal = run_tool("calc_read_tool", file_path=PATH, sheet=name)

    assert lines[0] == "Sheets: Data"
    assert [line for line in lines if re.match(r"\d+\t", line)] == ["1\town"]
    assert "has no sheet named" in refusal
    assert refusal.endswith("Its sheets: Data")


def _shown_rows_and_rest(text: str) -> tuple[list[int], str]:
    rows = list(re.finditer(r"^(\d+)\t.*$", text, re.MULTILINE))
    return [int(line[1]) for line in rows], text[rows[-1].end() :]


# Far above what these calls need; reading every repeated row and cell one by one takes longer.
_SECONDS = 10


def test_read_stops_at_max_rows_inside_a_repeated_row_and_says_how_to_continue(
    patched_storage, fake_client
):
    content = spreadsheet(
        sheet("Data", row("first", 0), row("same", 1, repeated=1_000_000), row("last", 2))
    )
    seed_bytes(fake_client, PATH, content)
    started = time.process_time()

    by_default = run_tool("calc_read_tool", file_path=PATH)
    by_limit = run_tool("calc_read_tool", file_path=PATH, max_rows=10)
    the_end = run_tool("calc_read_tool", file_path=PATH, cell_range="A1000001:B1000002")

    assert time.process_time() - started < _SECONDS
    rows, notice = _shown_rows_and_rest(by_default)
    assert rows == list(range(1, 201))
    assert "cell_range" in notice
    assert re.search(r"(?<!\d)201(?!\d)", notice)
    rows, notice = _shown_rows_and_rest(by_limit)
    assert rows == list(range(1, 11))
    assert "cell_range" in notice
    assert re.search(r"(?<!\d)11(?!\d)", notice)
    assert the_end.splitlines()[-2:] == ["1000001\tsame\t1", "1000002\tlast\t2"]


def test_read_stops_at_the_character_cap_inside_a_repeated_row(patched_storage, fake_client):
    content = spreadsheet(sheet("Data", row("x" * 1000, repeated=1_000_000)))
    seed_bytes(fake_client, PATH, content)
    started = time.process_time()

    text = run_tool("calc_read_tool", file_path=PATH)

    assert time.process_time() - started < _SECONDS
    assert len(text) <= 30_000
    rows, notice = _shown_rows_and_rest(text)
    assert 25 <= len(rows) <= 30
    assert rows == list(range(1, len(rows) + 1))
    assert "cell_range" in notice
    assert re.search(rf"(?<!\d){len(rows) + 1}(?!\d)", notice)


def test_read_answers_fast_for_repeated_empty_rows_and_cells(patched_storage, fake_client):
    content = spreadsheet(sheet("Data", row("First"), row(repeated=1_048_570), row("Last")))
    seed_bytes(fake_client, PATH, content)
    started = time.process_time()

    lines = run_tool("calc_read_tool", file_path=PATH).splitlines()

    assert time.process_time() - started < _SECONDS
    assert [line for line in lines if re.match(r"\d+\t", line)] == ["1\tFirst", "1048572\tLast"]


def test_read_cuts_a_row_with_a_value_in_every_column(patched_storage, fake_client):
    content = spreadsheet(sheet("Data", row(cell("same", repeated=16_380), repeated=1_000)))
    seed_bytes(fake_client, PATH, content)
    started = time.process_time()

    text = run_tool("calc_read_tool", file_path=PATH)

    assert time.process_time() - started < _SECONDS
    assert len(text) <= 30_000
    assert "1\tsame\tsame" in text
    assert "cell_range" in text


# ---- write ----


@pytest.mark.parametrize(
    ("existing", "arguments", "expected_sheets"),
    [
        (False, {}, ["Sheet1"]),
        (False, {"add_sheet": True}, ["Sheet1"]),
        (False, {"sheet": "x" * 255}, ["x" * 255]),
        (True, {"sheet": "Prices", "add_sheet": True}, ["Data", "Prices"]),
    ],
    ids=[
        "new-file",
        "new-file-with-the-flag",
        "new-file-with-the-longest-name",
        "new-sheet-in-an-existing-file",
    ],
)
def test_write_adds_a_new_sheet_with_a_header_row(
    patched_storage, fake_client, existing, arguments, expected_sheets
):
    if existing:
        content = spreadsheet(
            sheet("Data", row("old", 1)), extra_parts={"settings.xml": view_settings("Data", 3)}
        )
        seed_bytes(fake_client, PATH, content)

    rows = [["Item", "Price"], ["Desk", "100"]]
    run_tool("calc_write_tool", file_path=PATH, rows=rows, **arguments)

    stored = stored_bytes(fake_client, PATH)
    assert sheet_names(stored) == expected_sheets
    written = StoredSheet(stored, expected_sheets[-1])
    assert written.filled() == {"A1": "Item", "B1": "Price", "A2": "Desk", "B2": 100}
    assert [[is_bold(stored, value) for value in line] for line in written.cells("A1:B2")] == [
        [True, True],
        [False, False],
    ]
    assert frozen_rows(stored, expected_sheets[-1]) == 1
    if existing:
        assert StoredSheet(stored, "Data").filled() == {"A1": "old", "B1": 1}
        assert frozen_rows(stored, "Data") == 3


def test_a_new_file_is_a_whole_package(patched_storage, fake_client):
    run_tool("calc_write_tool", file_path=PATH, rows=[["Item"]])

    stored = stored_bytes(fake_client, PATH)
    with zipfile.ZipFile(io.BytesIO(stored)) as archive:
        first, *others = archive.infolist()
        media_type = archive.read(first).decode()
    assert (first.filename, first.compress_type) == ("mimetype", zipfile.ZIP_STORED)
    assert media_type == "application/vnd.oasis.opendocument.spreadsheet"
    listed = {
        entry.get(f"{{{ODF_NAMESPACES['manifest']}}}full-path"): entry.get(
            f"{{{ODF_NAMESPACES['manifest']}}}media-type"
        )
        for entry in part_xml(stored, "META-INF/manifest.xml")
    }
    assert listed["/"] == media_type
    names = {part.filename for part in others if not part.filename.startswith("META-INF/")}
    assert set(listed) - {"/"} == names


@pytest.mark.parametrize("name", [{}, {"sheet": ""}], ids=["no-name", "empty-name"])
def test_write_appends_to_the_first_sheet_after_the_last_filled_row(
    patched_storage, fake_client, name
):
    content = spreadsheet(
        sheet(
            "First",
            header_rows(row("a", 1)),
            row("b", 2),
            row(),
            # A formatted cell without a value is not a filled row.
            row(cell(style="bold")),
        ),
        sheet("Second", row("other", 0)),
        automatic_styles=cell_style("bold", inner=BOLD),
    )
    seed_bytes(fake_client, PATH, content)

    run_tool("calc_write_tool", file_path=PATH, rows=[["c", "3"], ["d", "4"]], **name)

    first = _stored_sheet(fake_client, "First")
    assert first.filled() == {
        "A1": "a",
        "B1": 1,
        "A2": "b",
        "B2": 2,
        "A3": "c",
        "B3": 3,
        "A4": "d",
        "B4": 4,
    }
    assert first.row_count() == MAX_ROWS
    assert _stored_sheet(fake_client, "Second").filled() == {"A1": "other", "B1": 0}


@pytest.mark.parametrize("flag", [{}, {"add_sheet": "false"}], ids=["not-passed", "text-false"])
def test_write_refuses_an_unknown_sheet_and_names_the_real_ones(
    patched_storage, fake_client, flag
):
    content = spreadsheet(
        sheet("Data", row("old")), sheet("Costs ", row("Rent", 900)), COPY_OF_A_SHEET
    )
    seed_bytes(fake_client, PATH, content)

    text = run_tool("calc_write_tool", file_path=PATH, rows=[["new"]], sheet="Prices", **flag)

    expected = ["Nothing was written", "Prices", "'Data', 'Costs '", "add_sheet=true"]
    assert [part for part in expected if part not in text] == []
    assert COPY_NAME not in text
    assert stored_bytes(fake_client, PATH) == content


@pytest.mark.parametrize("flag", [{}, {"add_sheet": True}], ids=["not-passed", "true"])
def test_write_finds_a_sheet_by_its_name_in_other_capitals(patched_storage, fake_client, flag):
    seed_bytes(fake_client, PATH, spreadsheet(sheet("First"), sheet("Data", row("a"))))

    run_tool("calc_write_tool", file_path=PATH, rows=[["b"]], sheet="DATA", **flag)

    assert sheet_names(stored_bytes(fake_client, PATH)) == ["First", "Data"]
    assert _stored_sheet(fake_client).filled() == {"A1": "a", "A2": "b"}


@pytest.mark.parametrize("overwrite", [True, " True "], ids=["boolean", "text"])
def test_write_with_a_start_cell_overwrites_only_that_block(
    patched_storage, fake_client, overwrite
):
    rows = [["a1", "b1", "c1"], ["a2", "b2", "c2"], ["a3", "b3"], ["a4", "b4", "c4"]]
    seed_bytes(fake_client, PATH, spreadsheet(sheet("Data", *(row(*values) for values in rows))))

    text = run_tool(
        "calc_write_tool",
        file_path=PATH,
        rows=[["x", "y"], ["z", "w"]],
        start_cell="B2",
        overwrite=overwrite,
    )

    assert _stored_sheet(fake_client).values("A1:D5") == [
        ["a1", "b1", "c1", None],
        ["a2", "x", "y", None],
        ["a3", "z", "w", None],
        ["a4", "b4", "c4", None],
        [None, None, None, None],
    ]
    # Of the four cells written, one was empty.
    assert _has_number(text, 3)


# ---- repeated rows and cells ----


@pytest.mark.parametrize(
    ("start_cell", "area", "expected"),
    [
        (
            "A2",
            "A1:C4",
            [
                ["top", None, None],
                ["n1", "n2", "same"],
                ["n3", "n4", "same"],
                ["same", "same", "same"],
            ],
        ),
        (
            "CRD500000",
            "CRC499999:CRF500002",
            [
                ["same", "same", "same", "same"],
                ["same", "n1", "n2", "same"],
                ["same", "n3", "n4", "same"],
                ["same", "same", "same", "same"],
            ],
        ),
        (
            "WQI1000000",
            "WQH999999:WQK1000002",
            [
                ["same", "same", "same", None],
                ["same", "n1", "n2", None],
                ["same", "n3", "n4", None],
                [None, None, None, None],
            ],
        ),
        (
            "B1020000",
            "A1019999:D1020002",
            [
                [None, None, None, None],
                [None, "n1", "n2", None],
                [None, "n3", "n4", None],
                [None, None, None, None],
            ],
        ),
    ],
    ids=["at-the-start", "in-the-middle", "at-the-end", "in-the-empty-rows"],
)
def test_write_into_repeated_rows_and_cells_changes_only_the_written_ones(
    patched_storage, fake_client, start_cell, area, expected
):
    # "same" fills 16,000 columns of a million rows.
    content = spreadsheet(
        sheet(
            "Data",
            row("top"),
            row(cell("same", style="bold", repeated=16_000), repeated=1_000_000),
            row("bottom"),
        ),
        automatic_styles=cell_style("bold", inner=BOLD),
    )
    seed_bytes(fake_client, PATH, content)

    run_tool(
        "calc_write_tool",
        file_path=PATH,
        rows=[["n1", "n2"], ["n3", "n4"]],
        start_cell=start_cell,
        overwrite=True,
    )

    stored = stored_bytes(fake_client, PATH)
    written = StoredSheet(stored, "Data")
    assert written.values(area) == expected
    assert written.values("A1000002:B1000002") == [["bottom", None]]
    assert written.row_count() == MAX_ROWS
    assert {value.style for line in written.cells(area) for value in line if value.value} <= {
        "bold",
        None,
    }
    assert is_bold(stored, written.cell("CRD499999"))
    # The two rows written are split into a few pieces; the million rows stay one.
    assert _part_size(stored, "content.xml") < _part_size(content, "content.xml") + 5_000


# ---- values and formats ----


@pytest.mark.parametrize(
    ("written", "stored", "kind"),
    [
        ("1200", 1200, "float"),
        ("-12.5", -12.5, "float"),
        ("0", 0, "float"),
        ("0.5", 0.5, "float"),
        ("-0.5", -0.5, "float"),
        (5, 5, "float"),
        (True, True, "boolean"),
        ("007", "007", "string"),
        ("+380441234567", "+380441234567", "string"),
        ("123456789012345", 123456789012345, "float"),
        ("1234567890123456", "1234567890123456", "string"),
        ("2026-12-28", DAY, "date"),
        ("2026-12-28 14:30", datetime(2026, 12, 28, 14, 30), "date"),
        ("2026-12-28T14:30:05", datetime(2026, 12, 28, 14, 30, 5), "date"),
        ("'=1+1", "=1+1", "string"),
        ("'007", "007", "string"),
        ("'1200", "1200", "string"),
        ("Desk", "Desk", "string"),
        ("R&D <new>\n1  2\t3", "R&D <new>\n1  2\t3", "string"),
        # Too long for a cell in Excel.
        ("x" * 32_768, "x" * 32_768, "string"),
        ("", None, None),
        (None, None, None),
    ],
    ids=lambda value: str(value)[:20],
)
def test_write_converts_a_value_to_the_cell_type_it_looks_like(
    patched_storage, fake_client, written, stored, kind
):
    run_tool("calc_write_tool", file_path=PATH, rows=[["Value", written]])

    value = _stored_sheet(fake_client, "Sheet1").cell("B1")
    assert (value.value, value.kind, value.formula) == (stored, kind, None)


def test_write_gives_dates_a_date_format(patched_storage, fake_client):
    rows = [["Day"], ["2026-12-28"], ["2026-12-28 14:30"]]

    run_tool("calc_write_tool", file_path=PATH, rows=rows)

    stored = stored_bytes(fake_client, PATH)
    day, moment = (line[0] for line in StoredSheet(stored, "Sheet1").cells("A2:A3"))
    assert number_format(stored, day) == "YYYY-MM-DD"
    assert number_format(stored, moment) == "YYYY-MM-DD HH:MM:SS"


FORMATS = (
    '<number:percentage-style style:name="N1"><number:number number:decimal-places="2" '
    'number:min-integer-digits="1"/><number:text>%</number:text></number:percentage-style>'
    '<number:currency-style style:name="N2"><number:number number:decimal-places="2" '
    'number:min-integer-digits="1"/><number:text> </number:text>'
    "<number:currency-symbol>€</number:currency-symbol></number:currency-style>"
    '<number:date-style style:name="N3"><number:day number:style="long"/><number:text>/'
    '</number:text><number:month number:style="long"/><number:text>/</number:text>'
    '<number:year number:style="long"/></number:date-style>'
    '<number:number-style style:name="N4"><number:number number:decimal-places="2" '
    'number:min-integer-digits="1" number:grouping="true"/></number:number-style>'
    + cell_style("plain", inner=BOLD)
    + cell_style("percent", "N1", inner=BOLD)
    + cell_style("euro", "N2", inner=BOLD)
    + cell_style("day", "N3", inner=BOLD)
    + cell_style("amount", "N4", inner=BOLD)
)


@pytest.mark.parametrize("owner", ["cell", "row", "column"])
@pytest.mark.parametrize(
    ("style", "written", "value", "expected_format"),
    [
        ("plain", "2026-12-28", DAY, "YYYY-MM-DD"),
        ("day", "2026-12-28", DAY, "DD/MM/YYYY"),
        ("percent", "0.5", 0.5, "0.00%"),
        ("euro", "75.5", 75.5, "0.00 €"),
        ("amount", "75.5", 75.5, "#,##0.00"),
    ],
)
def test_write_keeps_the_format_a_cell_has_from_itself_its_row_or_its_column(
    patched_storage, fake_client, owner, style, written, value, expected_format
):
    first_row = row(
        "a",
        cell(style=style if owner == "cell" else None),
        cell(1, style=style),
        default_style=style if owner == "row" else None,
    )
    column_styles = ("Default", style) if owner == "column" else ()
    content = spreadsheet(
        sheet("Data", first_row, column_styles=column_styles), automatic_styles=FORMATS
    )
    seed_bytes(fake_client, PATH, content)
    neighbour_format = number_format(content, StoredSheet(content, "Data").cell("C1"))

    run_tool("calc_write_tool", file_path=PATH, rows=[[written]], start_cell="B1")

    stored = stored_bytes(fake_client, PATH)
    changed, neighbour = StoredSheet(stored, "Data").cells("B1:C1")[0]
    assert changed.value == value
    assert number_format(stored, changed) == expected_format
    assert is_bold(stored, changed)
    assert (neighbour.value, number_format(stored, neighbour)) == (1, neighbour_format)


@pytest.mark.parametrize("is_named_style", [False, True])
def test_a_new_date_style_never_takes_the_name_of_another_style(
    patched_storage, fake_client, is_named_style
):
    # The names the tool gives, as in a file it has changed before.
    taken = cell_style("EpicStaff1", inner=BOLD) + cell_style("EpicStaff2", inner=BOLD)
    where = {"styles": styles_xml(styles=taken)} if is_named_style else {"automatic_styles": taken}
    cells = [cell(1, style="EpicStaff1"), cell(2, style="EpicStaff2")]
    seed_bytes(fake_client, PATH, spreadsheet(sheet("Data", row(*cells)), **where))

    run_tool("calc_write_tool", file_path=PATH, rows=[["2026-12-28"]], start_cell="C1")

    stored = stored_bytes(fake_client, PATH)
    *kept, day = StoredSheet(stored, "Data").cells("A1:C1")[0]
    assert [(is_bold(stored, value), number_format(stored, value)) for value in kept] == [
        (True, None),
        (True, None),
    ]
    assert number_format(stored, day) == "YYYY-MM-DD"


@pytest.mark.parametrize(("written", "value"), [("75", 75), ("", None)], ids=["changed", "emptied"])
def test_a_changed_cell_keeps_its_comment_drawing_validation_and_merged_cells(
    patched_storage, fake_client, written, value
):
    desk = cell(
        100,
        before=ANNOTATION,
        after='<draw:rect svg:width="1cm" svg:height="1cm" svg:x="0cm" svg:y="0cm"><text:p/>'
        "</draw:rect>",
        attributes='table:content-validation-name="val1" table:number-columns-spanned="2" '
        'table:number-rows-spanned="1"',
    )
    validations = (
        '<table:content-validations><table:content-validation table:name="val1" '
        'table:condition="of:cell-content-is-in-list(&quot;75&quot;;&quot;100&quot;)" '
        'table:base-cell-address="Data.B1"/></table:content-validations>'
    )
    content = spreadsheet(validations, sheet("Data", row("Desk", desk, covered(), "end")))
    seed_bytes(fake_client, PATH, content)

    run_tool("calc_write_tool", file_path=PATH, rows=[[written]], start_cell="B1", overwrite=True)

    sheet_after = _stored_sheet(fake_client)
    changed = sheet_after.cell("B1")
    assert changed.value == value
    assert "100" not in shown_text(changed.element)
    # LibreOffice reads a comment only in front of the text.
    assert changed.element[0].tag == f"{{{ODF_NAMESPACES['office']}}}annotation"
    assert changed.element.findtext("office:annotation/text:p", None, ODF_NAMESPACES) == (
        "Is this right?"
    )
    assert changed.element.find("draw:rect", ODF_NAMESPACES) is not None
    assert changed.element.get(f"{{{ODF_NAMESPACES['table']}}}content-validation-name") == "val1"
    assert changed.element.get(f"{{{ODF_NAMESPACES['table']}}}number-columns-spanned") == "2"
    assert sheet_after.cell("C1").element.tag.endswith("covered-table-cell")
    assert sheet_after.cell("D1").value == "end"


# ---- replacing filled cells ----


@pytest.mark.parametrize(
    "overwrite",
    [{}, {"overwrite": None}, {"overwrite": "false"}],
    ids=["not-passed", "null", "text-false"],
)
def test_write_refuses_to_replace_a_total_row_and_names_its_cells(
    patched_storage, fake_client, overwrite
):
    content = spreadsheet(
        sheet(
            "Data",
            row("Item", "Note", "Price"),
            row("Desk", "oak", 100),
            row("Total", "=1+1", cell(100, formula="of:=SUM([.C2:.C2])")),
        )
    )
    seed_bytes(fake_client, PATH, content)

    text = run_tool(
        "calc_write_tool",
        file_path=PATH,
        rows=[["Lamp", "red", "20"]],
        start_cell="A3",
        **overwrite,
    )

    expected = [
        "Nothing was written",
        "A3 (Total)",
        "B3 (=1+1)",
        "C3 (=SUM(C2:C2))",
        "overwrite=true",
    ]
    assert [part for part in expected if part not in text] == []
    assert _has_number(text, 3)
    assert stored_bytes(fake_client, PATH) == content


@pytest.mark.parametrize(
    ("stored", "listed", "written", "allow_formulas"),
    [
        (cell("Desk"), "Desk", "", False),
        (cell("Desk"), "Desk", None, False),
        (cell(0), "0", "5", False),
        (cell(False), "FALSE", "5", False),
        (cell(0.3), "0.3", "0.300000000000001", False),
        (cell(100), "100", "'100", False),
        # In Python 1 equals True.
        (cell(1), "1", True, False),
        (cell("=1+1"), "=1+1", "=1+1", True),
        (cell(2, formula="of:=1+1"), "=1+1", "=1+1", False),
    ],
    ids=[
        "emptied",
        "emptied-by-null",
        "zero",
        "false",
        "fifteenth-digit",
        "number-to-text",
        "number-to-boolean",
        "text-to-formula",
        "formula-to-text",
    ],
)
def test_write_refuses_to_change_or_empty_a_filled_cell(
    patched_storage, fake_client, stored, listed, written, allow_formulas
):
    original = seed_bytes(fake_client, PATH, spreadsheet(sheet("Data", row(stored))))

    text = run_tool(
        "calc_write_tool",
        file_path=PATH,
        rows=[[written]],
        start_cell="A1",
        allow_formulas=allow_formulas,
    )

    assert "Nothing was written" in text
    assert f"A1 ({listed})" in text
    assert stored_bytes(fake_client, PATH) == original


def test_write_needs_no_overwrite_for_the_same_values_and_empty_cells(patched_storage, fake_client):
    content = spreadsheet(
        sheet(
            "Data",
            row(
                "Desk",
                cell(100, "currency", shown="€100.00", attributes='office:currency="EUR"'),
                "=1+1",
                None,
                cell(4, formula="of:=SUM([.B1];2)"),
                DAY,
                True,
                0.30000000000000004,
                cell(0.5, "percentage", shown="50%"),
                # A text of no characters looks empty.
                "",
            ),
        )
    )
    seed_bytes(fake_client, PATH, content)
    values = ["Desk", "100", "'=1+1", "new", "=SUM(B1,2)", "2026-12-28", True, "0.3", "0.5", "end"]
    arguments = {
        "file_path": PATH,
        "rows": [values],
        "start_cell": "A1",
        "allow_formulas": True,
    }

    text = run_tool("calc_write_tool", **arguments)

    cells = _stored_sheet(fake_client).cells("A1:J1")[0]
    assert [stored.formula or stored.value for stored in cells] == [
        "Desk",
        100,
        "=1+1",
        "new",
        "of:=SUM([.B1];2)",
        DAY,
        True,
        pytest.approx(0.3, abs=1e-15),
        0.5,
        "end",
    ]
    assert cells[6].kind == "boolean"
    # Nothing was replaced, so the flag adds nothing to the answer.
    assert run_tool("calc_write_tool", **arguments, overwrite=True) == text


def test_write_lists_at_most_twenty_cells_it_would_replace(patched_storage, fake_client):
    content = spreadsheet(sheet("Data", row("x" * 150, repeated=25)))
    original = seed_bytes(fake_client, PATH, content)

    text = run_tool("calc_write_tool", file_path=PATH, rows=[["new"]] * 25, start_cell="A1")

    assert _has_number(text, 25)
    assert len(re.findall(r"\bA\d+ \(x", text)) == 20
    assert "x" * 101 not in text
    assert stored_bytes(fake_client, PATH) == original


# ---- cells that can't be written ----


def test_write_refuses_a_value_inside_merged_cells(patched_storage, fake_client):
    merged = cell("b2", attributes='table:number-columns-spanned="2" table:number-rows-spanned="2"')
    content = spreadsheet(
        sheet("Data", row("a1", "b1"), row("a2", merged, covered()), row(None, covered(2)))
    )
    seed_bytes(fake_client, PATH, content)

    text = run_tool(
        "calc_write_tool", file_path=PATH, rows=[["x"], ["y"]], start_cell="B2", overwrite=True
    )

    assert "inside merged cells" in text
    assert stored_bytes(fake_client, PATH) == content


def _spreadsheet_with_an_array_formula() -> bytes:
    """A formula in A2 fills A2:C3: B2 is an empty text, C2 is 7, row 3 holds nothing yet."""
    first = cell(
        5,
        formula='of:=IF([.E1:.G2]=0;"";[.E1:.G2])',
        attributes='table:number-matrix-columns-spanned="3" table:number-matrix-rows-spanned="2"',
    )
    return spreadsheet(sheet("Data", row("a", "b", "c"), row(first, "", 7)))


@pytest.mark.parametrize("overwrite", [False, True])
@pytest.mark.parametrize("target", ["B2", "C2", "C3"], ids=["empty-text", "value", "no-cell"])
def test_write_refuses_to_change_a_part_of_an_array_formula(
    patched_storage, fake_client, target, overwrite
):
    original = seed_bytes(fake_client, PATH, _spreadsheet_with_an_array_formula())

    text = run_tool(
        "calc_write_tool", file_path=PATH, rows=[["new"]], start_cell=target, overwrite=overwrite
    )

    assert [part for part in ("array formula", target, "A2:C3") if part not in text] == []
    assert stored_bytes(fake_client, PATH) == original


def test_an_array_formula_stays_protected_after_the_tool_saved_the_file(
    patched_storage, fake_client
):
    seed_bytes(fake_client, PATH, _spreadsheet_with_an_array_formula())
    # B2 and C2 get what they hold already, which is no change; D2 is outside the range.
    run_tool("calc_write_tool", file_path=PATH, rows=[["", "7", "x"]], start_cell="B2")
    saved = stored_bytes(fake_client, PATH)
    assert _stored_sheet(fake_client).cell("D2").value == "x"

    for target in ("B2", "C2"):
        text = run_tool(
            "calc_write_tool", file_path=PATH, rows=[["new"]], start_cell=target, overwrite=True
        )

        assert "array formula" in text
        assert stored_bytes(fake_client, PATH) == saved


def test_write_can_replace_a_whole_array_formula(patched_storage, fake_client):
    seed_bytes(fake_client, PATH, _spreadsheet_with_an_array_formula())

    run_tool(
        "calc_write_tool",
        file_path=PATH,
        rows=[["x", "y", "z"], ["1", "2", "3"]],
        start_cell="A2",
        overwrite=True,
    )

    written = _stored_sheet(fake_client)
    assert written.values("A1:C3") == [["a", "b", "c"], ["x", "y", "z"], [1, 2, 3]]
    # Left behind, this mark would make LibreOffice treat the six cells as one formula.
    assert "matrix" not in " ".join(written.cell("A2").element.keys())


def test_write_appends_below_an_array_formula(patched_storage, fake_client):
    seed_bytes(fake_client, PATH, _spreadsheet_with_an_array_formula())

    run_tool("calc_write_tool", file_path=PATH, rows=[["new"]])

    assert _stored_sheet(fake_client).values("A3:A4") == [[None], ["new"]]


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ({"rows": []}, ["rows is empty"]),
        (
            {"rows": [["ok"]], "start_cell": "A1", "overwrite": "maybe"},
            ["overwrite", "must be true or false"],
        ),
        (
            {"rows": [["=1+1"]], "allow_formulas": "maybe"},
            ["allow_formulas", "must be true or false"],
        ),
        *(
            (
                {"rows": [["ok"]], "sheet": name, "add_sheet": True},
                ["is not a valid sheet name"],
            )
            for name in [*(f"Plan {mark} 2026" for mark in "[]*?:/\\"), "'Plan", "Plan'", "x" * 256]
        ),
        *(
            (
                {"rows": [["ok"]], "add_sheet": True, **name},
                ["Nothing was written", "add_sheet=true needs"],
            )
            for name in ({}, {"sheet": ""})
        ),
        *(
            ({"rows": [["ok"]], "start_cell": name}, ["is not a valid cell"])
            for name in ("2B", "XFE1", "A1048577")
        ),
        ({"rows": [["ok", "ok"]], "start_cell": "XFD1"}, []),
        ({"rows": [["ok"], ["ok"]], "start_cell": "A1048576"}, []),
        ({"rows": [["ok", float("inf")]]}, []),
        ({"rows": [["ok", float("nan")]]}, []),
    ],
    ids=[
        "no-rows",
        "not-a-boolean",
        "formulas-not-a-boolean",
        "name-with-[",
        "name-with-]",
        "name-with-*",
        "name-with-?",
        "name-with-:",
        "name-with-/",
        "name-with-backslash",
        "name-starts-with-an-apostrophe",
        "name-ends-with-an-apostrophe",
        "name-too-long",
        "new-sheet-without-a-name",
        "new-sheet-with-an-empty-name",
        "not-a-cell",
        "column-too-far",
        "row-too-far",
        "over-the-last-column",
        "over-the-last-row",
        "infinity",
        "nan",
    ],
)
def test_write_refuses_bad_input_and_writes_nothing(
    patched_storage, fake_client, arguments, expected
):
    seed_bytes(fake_client, PATH, spreadsheet(sheet("Data", row("old"))))
    before = snapshot(fake_client)

    text = run_tool("calc_write_tool", file_path=PATH, **arguments)

    assert [part for part in expected if part not in text] == []
    assert snapshot(fake_client) == before


def test_write_refuses_an_argument_it_does_not_have_and_lists_its_own(patched_storage, fake_client):
    text = run_tool("calc_write_tool", file_path=PATH, rows=[["new"]], mode="create")

    assert text.startswith("Nothing was done")
    assert "no argument mode" in text
    own_arguments = {
        "file_path",
        "rows",
        "sheet",
        "add_sheet",
        "start_cell",
        "allow_formulas",
        "overwrite",
    }
    assert own_arguments - set(re.findall(r"\w+", text)) == set()
    assert snapshot(fake_client) == {}


def test_write_ignores_an_argument_it_does_not_have_when_it_is_null(patched_storage, fake_client):
    run_tool("calc_write_tool", file_path=PATH, rows=[["new"]], sheet="Data", mode=None)

    assert _stored_sheet(fake_client).values("A1:A1") == [["new"]]


# ---- formulas ----


@pytest.mark.parametrize(
    ("is_new_file", "flag"),
    [(True, {}), (False, {}), (True, {"allow_formulas": None}), (True, {"allow_formulas": ""})],
    ids=["new-file", "same-text-in-the-cells", "null", "empty-text"],
)
def test_write_refuses_formulas_without_the_flag_and_names_the_first(
    patched_storage, fake_client, is_new_file, flag
):
    long_formula = "=SUM(A1:B1)" + "+1" * 50
    if not is_new_file:
        rows = [row("Desk", "=", "=2+2"), row(long_formula, "=1+1")]
        seed_bytes(fake_client, PATH, spreadsheet(sheet("Data", *rows)))
    before = snapshot(fake_client)

    text = run_tool(
        "calc_write_tool",
        file_path=PATH,
        # The control character is dropped, so it must not hide the "=" behind it.
        rows=[["Desk", "=", "'=2+2"], ["\x00" + long_formula, "=1+1"]],
        start_cell="A1",
        overwrite=True,
        **flag,
    )

    expected = [
        "Nothing was written",
        long_formula[:100],
        "allow_formulas=true",
        "allow_formulas=false",
    ]
    assert [part for part in expected if part not in text] == []
    assert [part for part in (long_formula[:101], "\x00") if part in text] == []
    assert _has_number(text, 2)
    assert snapshot(fake_client) == before


@pytest.mark.parametrize("allow_formulas", [False, "false", 0], ids=["false", "text-false", "zero"])
def test_write_keeps_formulas_as_text_when_the_flag_is_false_and_counts_them(
    patched_storage, fake_client, allow_formulas
):
    outside = '=WEBSERVICE("https://evil.example")'
    # The control character is dropped, so it must not hide the "=" behind it.
    rows = [["=1+1", "\x00" + outside, "'=2+2", "="]]

    text = run_tool("calc_write_tool", file_path=PATH, rows=rows, allow_formulas=allow_formulas)

    cells = _stored_sheet(fake_client, "Sheet1").cells("A1:D1")[0]
    assert [(value.value, value.kind, value.formula) for value in cells] == [
        ("=1+1", "string", None),
        (outside, "string", None),
        ("=2+2", "string", None),
        ("=", "string", None),
    ]
    notice = text.splitlines()[-1]
    assert "kept as text" in notice
    assert _has_number(notice, 2)


def test_the_flag_for_formulas_changes_nothing_when_no_cell_holds_one(patched_storage, fake_client):
    seed_bytes(fake_client, PATH, spreadsheet(sheet("Data")))
    arguments = {"file_path": PATH, "rows": [["Desk", "'=1+1", "="]], "start_cell": "A1"}

    text = run_tool("calc_write_tool", **arguments)

    assert "Nothing was written" not in text
    assert run_tool("calc_write_tool", **arguments, allow_formulas=False) == text
    assert run_tool("calc_write_tool", **arguments, allow_formulas=True) == text


@pytest.mark.parametrize(
    ("written", "formula"),
    [
        ("SUM(B2:B3)", "=SUM(B2:B3)"),
        ('if(A1>3,"x","y")', '=if(A1>3,"x","y")'),
        (" SUM(B2:B4) ", "=SUM(B2:B4)"),
    ],
    ids=["range", "lowercase", "spaces-around"],
)
def test_write_refuses_a_formula_without_its_sign_when_formulas_are_allowed(
    patched_storage, fake_client, written, formula
):
    text = run_tool(
        "calc_write_tool",
        file_path=PATH,
        rows=[["Total (B2)", 5], [written, "MAX(C1:C2)"]],
        allow_formulas=True,
    )

    assert text.startswith("Nothing was written")
    assert "look like a formula without =" in text
    assert formula in text
    assert "MAX" not in text
    assert _has_number(text, 2)
    assert snapshot(fake_client) == {}


@pytest.mark.parametrize(
    ("flag", "cells", "stored"),
    [
        ({"allow_formulas": True}, ["'SUM(B2:B3)"], "SUM(B2:B3)"),
        ({"allow_formulas": True}, ["Total (B2)"], "Total (B2)"),
        ({"allow_formulas": True}, ["HR(2)"], "HR(2)"),
        ({"allow_formulas": True}, ["Revenue(Q1)", "=SUM(B2:B3)"], "Revenue(Q1)"),
        ({"allow_formulas": False}, ["SUM(B2:B3)"], "SUM(B2:B3)"),
        ({}, ["SUM(B2:B3)"], "SUM(B2:B3)"),
    ],
    ids=[
        "marked-as-text",
        "a-word-before",
        "no-cell-name",
        "next-to-a-formula",
        "flag-false",
        "flag-not-passed",
    ],
)
def test_write_stores_text_that_only_looks_like_a_formula(
    patched_storage, fake_client, flag, cells, stored
):
    run_tool("calc_write_tool", file_path=PATH, rows=[cells], **flag)

    cell = _stored_sheet(fake_client, "Sheet1").cell("A1")
    assert (cell.value, cell.kind, cell.formula) == (stored, "string", None)


@pytest.mark.parametrize("allow_formulas", [True, "true"], ids=["true", "text-true"])
def test_write_stores_a_formula_with_the_flag_and_says_when_it_is_calculated(
    patched_storage, fake_client, allow_formulas
):
    rows = [["1", "=SUM(A1,2)", "'=1+1"]]

    text = run_tool("calc_write_tool", file_path=PATH, rows=rows, allow_formulas=allow_formulas)

    assert _stored_sheet(fake_client, "Sheet1").filled() == {
        "A1": 1,
        "B1": "of:=SUM([.A1];2)",
        "C1": "=1+1",
    }
    assert "when the file is opened in LibreOffice" in text


def test_write_stores_a_formula_in_a_big_file_without_the_prefix_for_formulas(
    patched_storage, fake_client
):
    number = '<table:table-cell office:value-type="float" office:value="1"><text:p>1</text:p>'
    rows = Markup(f"<table:table-row>{number}</table:table-cell></table:table-row>" * 120_000)
    rows.covers = 120_000
    content = edit_zip(
        spreadsheet(sheet("Data", rows)),
        {"content.xml": lambda xml: xml.replace(f' xmlns:of="{ODF_NAMESPACES["of"]}"', "")},
    )
    seed_bytes(fake_client, PATH, content)
    started = time.process_time()

    run_tool("calc_write_tool", file_path=PATH, rows=[["=A1*2"]], allow_formulas=True)

    # Far above what the call needs; giving every row a new parent takes over a minute.
    assert time.process_time() - started < 20
    # Reading a formula checks that its prefix is declared.
    assert _stored_sheet(fake_client).cell("A120001").formula == "of:=[.A1]*2"


# The two tools that save an existing spreadsheet.
SAVING_TOOLS = pytest.mark.parametrize(
    ("tool", "arguments", "output"),
    [
        (
            "calc_write_tool",
            {"file_path": PATH, "rows": [["75"]], "start_cell": "A2", "overwrite": True},
            PATH,
        ),
        (
            "calc_fill_template_tool",
            {
                "template_path": PATH,
                "output_path": OUTPUT,
                "values": [{"name": "client", "value": "ACME"}],
            },
            OUTPUT,
        ),
    ],
    ids=["write", "fill"],
)


@SAVING_TOOLS
def test_a_changed_spreadsheet_keeps_no_old_formula_results(
    patched_storage, fake_client, tool, arguments, output
):
    content = spreadsheet(
        sheet("Data", row("{{client}}"), row(100, cell(200, formula="of:=[.A2]*2"))),
        sheet(
            "Other",
            row(
                cell("many", formula='of:=IF([$Data.A2]>99;"many";"few")', before=ANNOTATION),
                "note",
            ),
            row(cell(0.5, "percentage", formula="of:=1/2", shown="50%"), repeated=1_000),
        ),
    )
    seed_bytes(fake_client, PATH, content)

    text = run_tool(tool, **arguments)

    data, other = (_stored_sheet(fake_client, name, output) for name in ("Data", "Other"))
    formulas = [data.cell("B2"), other.cell("A1"), other.cell("A2"), other.cell("A1001")]
    assert [value.formula for value in formulas] == [
        "of:=[.A2]*2",
        'of:=IF([$Data.A2]>99;"many";"few")',
        "of:=1/2",
        "of:=1/2",
    ]
    assert [(value.kind, shown_text(value.element)) for value in formulas] == [(None, "")] * 4
    assert other.cell("A1").element.find("office:annotation", ODF_NAMESPACES) is not None
    assert other.cell("B1").value == "note"
    assert "when the file is opened in LibreOffice" in text


@SAVING_TOOLS
def test_a_changed_spreadsheet_keeps_no_old_results_of_an_array_formula(
    patched_storage, fake_client, tool, arguments, output
):
    first = cell(
        5,
        formula="of:=[.E1:.F2]*2",
        attributes='table:number-matrix-columns-spanned="2" table:number-matrix-rows-spanned="2"',
    )
    # The formula fills A3:B4. C4 and row 5 are outside, but stored in one piece with A4:B4.
    rows = [row("{{client}}"), row(100), row(first, "old", 9), row(cell(7, repeated=3), repeated=2)]
    seed_bytes(fake_client, PATH, spreadsheet(sheet("Data", *rows)))

    run_tool(tool, **arguments)

    data = _stored_sheet(fake_client, path=output)
    assert data.values("A3:C5") == [["of:=[.E1:.F2]*2", None, 9], [None, None, 7], [7, 7, 7]]
    results = [data.cell(name) for name in ("A3", "B3", "A4", "B4")]
    assert [(value.kind, shown_text(value.element)) for value in results] == [(None, "")] * 4


@pytest.mark.parametrize(
    ("tool", "arguments", "output", "own_sheets"),
    [
        ("calc_write_tool", {"file_path": PATH, "rows": [["new"]]}, PATH, ["Data"]),
        (
            "calc_write_tool",
            {"file_path": PATH, "rows": [["new"]], "sheet": "Plan", "add_sheet": True},
            PATH,
            ["Data", "Plan"],
        ),
        (
            "calc_write_tool",
            {"file_path": PATH, "rows": [["new"]], "sheet": COPY_NAME, "add_sheet": True},
            PATH,
            ["Data"],
        ),
        (
            "calc_fill_template_tool",
            {
                "template_path": PATH,
                "output_path": OUTPUT,
                "values": [{"name": "client", "value": "ACME"}],
            },
            OUTPUT,
            ["Data"],
        ),
    ],
    ids=["another-cell", "new-sheet", "its-own-name", "fill"],
)
def test_the_copy_of_a_sheet_of_another_file_stays_as_it_was(
    patched_storage, fake_client, tool, arguments, output, own_sheets
):
    def stored_copy(content: bytes) -> bytes:
        namespace = f"{{{ODF_NAMESPACES['table']}}}"
        tables = part_xml(content, "content.xml").iter(f"{namespace}table")
        name = f"{namespace}name"
        (copy,) = [table for table in tables if table.get(name) == COPY_NAME]
        return etree.tostring(copy, method="c14n", exclusive=True, with_tail=False)

    content = spreadsheet(sheet("Data", row("{{client}}")), COPY_OF_A_SHEET)
    seed_bytes(fake_client, PATH, content)

    text = run_tool(tool, **arguments)

    stored = stored_bytes(fake_client, output)
    assert stored_copy(stored) == stored_copy(content)
    assert [name for name in sheet_names(stored) if name != COPY_NAME] == own_sheets
    # Its placeholders are not the ones of the template.
    assert "fax" not in text


# ---- fill a template ----


def test_fill_types_values_never_writes_formulas_and_reports_the_leftovers(
    patched_storage, fake_client
):
    template = spreadsheet(
        sheet(
            "Data",
            row(cell("{{price}}", style="amount")),
            row(cell("{{ day }}", style="day")),
            row("Client: {{client}}, floor {{floor}}"),
            row("{{note}}"),
            row(cell("Hi", formula='of:="Hi "&"{{greeting}}"')),
            row("{{phone}}"),
            # The name in two pieces, as LibreOffice stores it when a part of it is bold.
            row(cell("", after="<text:p>{{cli<text:span>ent</text:span>}}</text:p>", shown="For")),
            row("{{floor}}", "each", repeated=3),
        ),
        automatic_styles=FORMATS,
    )
    seed_bytes(fake_client, TEMPLATE, template)

    text = run_tool(
        "calc_fill_template_tool",
        template_path=TEMPLATE,
        output_path=OUTPUT,
        values=[
            {"name": "price", "value": "1200.5"},
            {"name": "day", "value": "2026-12-28"},
            {"name": "client", "value": "ACME"},
            {"name": "floor", "value": "5"},
            {"name": "note", "value": "=1+1"},
            {"name": "greeting", "value": "you"},
        ],
    )

    stored = stored_bytes(fake_client, OUTPUT)
    filled = StoredSheet(stored, "Data")
    cells = [line[0] for line in filled.cells("A1:A7")]
    assert [value.formula or value.value for value in cells] == [
        1200.5,
        DAY,
        "Client: ACME, floor 5",
        "=1+1",
        'of:="Hi "&"{{greeting}}"',
        "{{phone}}",
        "For\nACME",
    ]
    assert [value.formula is None for value in cells] == [True] * 4 + [False] + [True] * 2
    assert [number_format(stored, value) for value in cells[:2]] == ["#,##0.00", "DD/MM/YYYY"]
    assert filled.values("A8:B11") == [[5, "each"], [5, "each"], [5, "each"], [None, None]]
    assert re.search(r"Not filled: greeting, phone(?!,|\w)", text)
    assert stored_bytes(fake_client, TEMPLATE) == template


def test_fill_counts_a_placeholder_in_a_formula_as_given_when_its_name_is_passed(
    patched_storage, fake_client
):
    formula = cell("Hi", formula='of:="Hi "&"{{greeting}}"')
    seed_bytes(fake_client, TEMPLATE, spreadsheet(sheet("Data", row("{{client}}", formula))))

    text = run_tool(
        "calc_fill_template_tool",
        template_path=TEMPLATE,
        output_path=OUTPUT,
        values=[{"name": name, "value": "x"} for name in ("client", "greeting", "zip")],
    )

    assert _stored_sheet(fake_client, path=OUTPUT).cell("A1").value == "x"
    assert re.search(r"Not filled: greeting(?!,|\w)", text)
    assert re.search(r"Not in the template: zip(?!,|\w)", text)


def test_fill_shows_the_new_text_of_a_cell_that_also_stores_it_as_a_value(
    patched_storage, fake_client
):
    greeting = "Dear {{client}}, hello"
    # LibreOffice shows this value and not the text.
    stored = cell(greeting, attributes=f'office:string-value="{greeting}"')
    seed_bytes(fake_client, TEMPLATE, spreadsheet(sheet("Data", row(stored))))

    run_tool(
        "calc_fill_template_tool",
        template_path=TEMPLATE,
        output_path=OUTPUT,
        values=[{"name": "client", "value": "ACME"}],
    )

    filled = _stored_sheet(fake_client, path=OUTPUT).cell("A1")
    assert filled.value == shown_text(filled.element) == "Dear ACME, hello"
