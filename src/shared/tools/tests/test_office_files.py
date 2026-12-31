"""Rules shared by the eight Word and Excel tools: which files they refuse, what they say
when storage refuses them, and that nothing reaches stderr."""

import io
import json
import re
import subprocess
import sys
import time
import warnings
import zipfile
import zlib
from functools import cache
from pathlib import Path

import docx
import openpyxl
import pytest
from conftest import TEST_BUCKET, storage_module
from fakes import FakeS3Client, make_client_error
from office_samples import (
    add_sparkline,
    docx_bytes,
    drop_default_style,
    edit_zip,
    part_with_namespaces,
    recode_part,
    run_tool,
    seed_bytes,
    snapshot,
    xlsx_bytes,
)

NAME_VALUE = [{"name": "name", "value": "Bob"}]

# Arguments with which each tool opens the file at `path` and succeeds on the plain sample.
WORD_TOOLS = {
    "word_read_tool": lambda path: {"file_path": path},
    "word_write_tool": lambda path: {
        "file_path": path,
        "content": "# Title\n\n> quote\n\n- item\n\n1. item\n\n| a |\n|---|\n| b |\n",
        "mode": "append",
    },
    "word_edit_tool": lambda path: {"file_path": path, "old_text": "Hello", "new_text": "Bye"},
    "word_fill_template_tool": lambda path: {
        "template_path": path,
        "output_path": "docs/out.docx",
        "values": NAME_VALUE,
    },
    "word_comment_tool": lambda path: {"file_path": path, "text": "Hello", "comment": "Check"},
}
EXCEL_TOOLS = {
    "excel_read_tool": lambda path: {"file_path": path},
    "excel_write_tool": lambda path: {"file_path": path, "rows": [["new", "1"]]},
    "excel_fill_template_tool": lambda path: {
        "template_path": path,
        "output_path": "docs/out.xlsx",
        "values": NAME_VALUE,
    },
}
ARGUMENTS = {**WORD_TOOLS, **EXCEL_TOOLS}
READ_ONLY_TOOLS = {"word_read_tool", "excel_read_tool"}


@cache
def _sample(extension: str) -> bytes:
    if extension == ".docx":
        document = docx.Document()
        document.add_paragraph("Hello {{name}}")
        return docx_bytes(document)
    workbook = openpyxl.Workbook()
    workbook.active.title = "Data"
    workbook.active.append(["Hello", "{{name}}"])
    return xlsx_bytes(workbook)


# ---- files the tools refuse ----


def _padded(extension: str, names: tuple[str, str], megabytes: int, start: bytes) -> bytes:
    """The sample plus two entries of `megabytes` each, which pack to a few KB."""
    padding = b" " * (megabytes * 1024 * 1024)
    output = io.BytesIO(_sample(extension))
    with zipfile.ZipFile(output, "a", zipfile.ZIP_DEFLATED) as archive:
        for name in names:
            archive.writestr(name, start + padding)
    return output.getvalue()


@cache
def _unpacks_to_over_50_mb(extension: str) -> bytes:
    return _padded(extension, ("padding1.bin", "padding2.bin"), 26, b"")


@cache
def _with_over_20_mb_of_xml(extension: str) -> bytes:
    names = ("customXml/item91.xml", "customXml/_rels/item91.xml.rels")
    return _padded(extension, names, 11, b"<empty/>")


@cache
def _with_over_20_mb_of_pictures(extension: str) -> bytes:
    folder = {".docx": "word", ".xlsx": "xl"}[extension]
    names = (f"{folder}/media/image8.png", f"{folder}/media/image9.png")
    return _padded(extension, names, 11, b"\x89PNG\r\n\x1a\n")


def _of_the_other_kind(extension: str) -> bytes:
    return _sample({".docx": ".xlsx", ".xlsx": ".docx"}[extension])


# The part that holds the text of the sample.
MAIN_PART = {".docx": "word/document.xml", ".xlsx": "xl/worksheets/sheet1.xml"}


def _with_cut_off_xml(extension: str) -> bytes:
    return edit_zip(
        _sample(extension), {MAIN_PART[extension]: lambda xml: xml[: len(xml) // 2]}
    )


# The files below open and work in python-docx and openpyxl, so only the tools' own checks
# can refuse them.


@cache
def _with_half_a_million_elements(extension: str) -> bytes:
    end, filling = {
        ".docx": ("<w:sectPr", "<w:p/>" * 510_000),
        ".xlsx": ("</sheetData>", "<row><c><v>1</v></c></row>" * 170_000),
    }[extension]
    return edit_zip(
        _sample(extension),
        {MAIN_PART[extension]: lambda xml: xml.replace(end, filling + end, 1)},
    )


@cache
def _with_over_a_million_elements(extension: str) -> bytes:
    """510,000 elements in the text and 510,000 in another part; about 5 MB of XML."""
    return edit_zip(
        _with_half_a_million_elements(extension),
        {"customXml/item91.xml": lambda _: f"<a>{'<b/>' * 510_000}</a>"},
    )


@cache
def _with_a_size_that_lies(extension: str) -> bytes:
    """The header of the main part tells the size and the checksum of its beginning only."""
    name = MAIN_PART[extension]
    output = io.BytesIO(_sample(extension))
    with zipfile.ZipFile(output) as archive:
        parts = {part: archive.read(part) for part in archive.namelist()}
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for part, data in parts.items():
            archive.writestr(part, data + b" " * 100_000 if part == name else data)
        # Closing the archive writes these values to its directory.
        entry = archive.getinfo(name)
        entry.file_size, entry.CRC = len(parts[name]), zlib.crc32(parts[name])
    return output.getvalue()


@cache
def _with_over_20_mb_of_xml_named_png(extension: str) -> bytes:
    """The main part itself carries a picture's name; its content type still says XML."""
    old_name = MAIN_PART[extension].rpartition("/")[2]
    output = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(_sample(extension))) as source,
        zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target,
    ):
        for name in source.namelist():
            data = source.read(name)
            if name == MAIN_PART[extension]:
                # Comments, because lxml itself refuses one 10 MB run of spaces.
                data += (b"<!--" + b" " * 1017 + b"-->") * (21 * 1024)
            elif name.endswith((".rels", "[Content_Types].xml")):
                data = data.replace(old_name.encode(), b"image1.png")
            target.writestr(name.replace(old_name, "image1.png"), data)
    return output.getvalue()


def _with_an_entity(extension: str) -> bytes:
    def declare(xml: str) -> str:
        root = re.search(r"<([\w:]+)", xml)
        doctype = f'<!DOCTYPE {root[1]} [<!ENTITY name "text">]>'
        return xml[: root.start()] + doctype + xml[root.start() :]

    return edit_zip(_sample(extension), {MAIN_PART[extension]: declare})


def _password_protected(_extension: str) -> bytes:
    """Office wraps an encrypted file in the old OLE container, which is not a zip."""
    return b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(2048)


# case -> (extension of the path, stored file or None, parts of the text)
WORD_CASES = {
    "wrong-extension": (".txt", _sample, ["is not a .docx file"]),
    "old-format": (".doc", _password_protected, ["is not a .docx file", "Save it as .docx"]),
    "writer-file": (".odt", _sample, ["is not a .docx file", "Use the Writer tools"]),
}
EXCEL_CASES = {
    "wrong-extension": (".txt", _sample, ["is not an .xlsx file"]),
    "old-format": (".xls", _password_protected, ["is not an .xlsx file", "Save it as .xlsx"]),
    "calc-file": (".ods", _sample, ["is not an .xlsx file", "Use the Calc tools"]),
}
SHARED_CASES = {
    "missing": (None, None, ["File not found: {path}"]),
    "over-10-mb": (None, _sample, ["10 MB"]),
    "unpacks-to-over-50-mb": (None, _unpacks_to_over_50_mb, ["50 MB"]),
    "over-20-mb-of-xml": (None, _with_over_20_mb_of_xml, ["20 MB"]),
    "other-kind-of-file": (None, _of_the_other_kind, ["can't be opened"]),
    "not-a-zip": (None, lambda _extension: b"just text", ["can't be opened"]),
    "password-protected": (None, _password_protected, ["can't be opened"]),
    "damaged": (None, _with_cut_off_xml, ["can't be opened"]),
    "over-a-million-elements": (None, _with_over_a_million_elements, ["1,000,000"]),
    "a-size-that-lies": (None, _with_a_size_that_lies, ["can't be opened"]),
    "over-20-mb-of-xml-named-png": (None, _with_over_20_mb_of_xml_named_png, ["20 MB"]),
    "an-entity": (None, _with_an_entity, ["can't be opened"]),
}
NOT_REFUSED = {
    # It makes a new workbook when the file is missing.
    ("excel_write_tool", "missing"),
    # It streams the file instead of parsing it whole.
    ("excel_read_tool", "over-20-mb-of-xml"),
    ("excel_read_tool", "over-a-million-elements"),
}
# Slow to build and read, and a variant of a case that runs for every tool.
ONLY_FOR = {"over-20-mb-of-xml-named-png": ("word_edit_tool", "excel_write_tool")}
REFUSALS = [
    pytest.param(tool, own_extension, case, *definition, id=f"{tool}-{case}")
    for tools, own_extension, own_cases in (
        (WORD_TOOLS, ".docx", WORD_CASES),
        (EXCEL_TOOLS, ".xlsx", EXCEL_CASES),
    )
    for tool in tools
    for case, definition in {**own_cases, **SHARED_CASES}.items()
    if (tool, case) not in NOT_REFUSED and tool in ONLY_FOR.get(case, ARGUMENTS)
]


@pytest.mark.parametrize(
    ("tool", "own_extension", "case", "extension", "build", "expected"), REFUSALS
)
def test_a_file_the_tool_cannot_work_with_is_refused_and_nothing_is_written(
    patched_storage, fake_client, monkeypatch, tool, own_extension, case, extension, build, expected
):
    path = f"docs/file{extension or own_extension}"
    if build is not None:
        seed_bytes(fake_client, path, build(own_extension))
    if case == "over-10-mb":
        real_head_object = fake_client.head_object
        monkeypatch.setattr(
            fake_client,
            "head_object",
            lambda **kwargs: {**real_head_object(**kwargs), "ContentLength": 10 * 1024 * 1024 + 1},
        )
    before = snapshot(fake_client)

    text = run_tool(tool, **ARGUMENTS[tool](path))

    assert [part for part in expected if part.format(path=path) not in text] == []
    assert snapshot(fake_client) == before


def _assert_the_call_worked(fake_client, tool: str, text: str, original: bytes) -> None:
    if tool in READ_ONLY_TOOLS:
        assert "Hello" in text
    else:
        path = _path_of(tool)
        output_path = ARGUMENTS[tool](path).get("output_path", path)
        assert snapshot(fake_client)[output_path] != original


@pytest.mark.parametrize(
    ("tool", "build"),
    [
        ("word_edit_tool", _with_over_20_mb_of_pictures),
        ("excel_write_tool", _with_over_20_mb_of_pictures),
        ("excel_read_tool", _with_over_20_mb_of_xml),
        ("excel_read_tool", _with_over_a_million_elements),
    ],
)
def test_the_xml_limits_spare_pictures_and_the_streaming_excel_read(
    patched_storage, fake_client, tool, build
):
    path = _path_of(tool)
    original = seed_bytes(fake_client, path, build(path[-5:]))

    text = run_tool(tool, **ARGUMENTS[tool](path))

    _assert_the_call_worked(fake_client, tool, text, original)


@pytest.mark.parametrize(
    ("tool", "extension", "template_tool_arguments", "expected"),
    [
        (tool, extension, arguments, expected)
        for tool, extension in (
            ("word_fill_template_tool", ".docx"),
            ("excel_fill_template_tool", ".xlsx"),
        )
        for arguments, expected in (
            ({"output_path": "docs/file{extension}", "overwrite": True}, "must differ"),
            ({"output_path": "/docs/file{extension}", "overwrite": True}, "must differ"),
            ({"output_path": "docs/existing{extension}"}, "already exists"),
            (
                {"output_path": "docs/existing{extension}", "overwrite": "false"},
                "already exists",
            ),
        )
    ],
)
def test_filling_a_template_never_overwrites_it_or_an_unnamed_existing_file(
    patched_storage, fake_client, tool, extension, template_tool_arguments, expected
):
    for name in ("file", "existing"):
        seed_bytes(fake_client, f"docs/{name}{extension}", _sample(extension))
    before = snapshot(fake_client)
    output_path = template_tool_arguments["output_path"].format(extension=extension)

    text = run_tool(
        tool,
        template_path=f"docs/file{extension}",
        values=NAME_VALUE,
        **{**template_tool_arguments, "output_path": output_path},
    )

    assert expected in text
    assert snapshot(fake_client) == before


# ---- namespaces, encodings and removed elements ----

OTHER_PART = {".docx": "word/media/other.xml", ".xlsx": "xl/media/other.xml"}


@pytest.mark.parametrize("tool", ["word_edit_tool", "excel_write_tool"])
@pytest.mark.parametrize(
    ("declarations", "elements", "is_refused"),
    # The limit is 200,000,000 elements x declarations.
    [(1_000, 199_990, False), (1_001, 199_990, True), (1_500, 1_000, False)],
    ids=["under-the-limit", "over-the-limit", "many-declarations-few-elements"],
)
def test_a_part_with_too_many_elements_times_namespaces_is_refused(
    patched_storage, fake_client, tool, declarations, elements, is_refused
):
    """Copying an element takes that many steps, and nothing can stop it."""
    path = _path_of(tool)
    part = part_with_namespaces(declarations, elements)
    content = edit_zip(_sample(path[-5:]), {OTHER_PART[path[-5:]]: lambda _: part})
    original = seed_bytes(fake_client, path, content)

    text = run_tool(tool, **ARGUMENTS[tool](path))

    assert ("declares too many XML namespaces" in text) == is_refused
    assert (snapshot(fake_client)[path] == original) == is_refused


@pytest.mark.parametrize("tool", ["word_edit_tool", "excel_write_tool"])
@pytest.mark.parametrize(
    ("encoding", "is_refused"), [("utf-7", True), ("utf-8-sig", False), ("utf-16", False)]
)
def test_only_an_encoding_that_can_hide_an_entity_is_refused(
    patched_storage, fake_client, tool, encoding, is_refused
):
    path = _path_of(tool)
    content = recode_part(_sample(path[-5:]), MAIN_PART[path[-5:]], encoding)
    original = seed_bytes(fake_client, path, content)

    text = run_tool(tool, **ARGUMENTS[tool](path))

    assert ("can't be opened" in text) == is_refused
    assert (snapshot(fake_client)[path] == original) == is_refused


@pytest.mark.parametrize("tool", ["word_edit_tool", "excel_write_tool"])
def test_a_picture_in_an_older_encoding_is_accepted(patched_storage, fake_client, tool):
    path = _path_of(tool)
    folder = {".docx": "word", ".xlsx": "xl"}[path[-5:]]
    name = f"{folder}/media/logo.svg"
    svg = '<svg xmlns="http://www.w3.org/2000/svg"><title>Café</title></svg>'
    content = edit_zip(_sample(path[-5:]), {name: lambda _: svg})
    original = seed_bytes(fake_client, path, recode_part(content, name, "iso-8859-1"))

    run_tool(tool, **ARGUMENTS[tool](path))

    assert snapshot(fake_client)[path] != original


def test_word_fill_repeats_a_row_with_very_many_elements_fast(patched_storage, fake_client):
    row = (
        f"<w:tr><w:tc><w:p><w:r><w:t>{{{{items.title}}}}</w:t></w:r>{'<w:proofErr/>' * 400_000}"
        "</w:p></w:tc></w:tr>"
    )
    table = f"<w:tbl><w:tblPr/><w:tblGrid><w:gridCol/></w:tblGrid>{row}</w:tbl><w:sectPr"
    content = edit_zip(
        _sample(".docx"), {MAIN_PART[".docx"]: lambda xml: xml.replace("<w:sectPr", table, 1)}
    )
    seed_bytes(fake_client, "docs/file.docx", content)
    started = time.process_time()

    run_tool(
        "word_fill_template_tool",
        template_path="docs/file.docx",
        output_path="docs/out.docx",
        values=NAME_VALUE,
        tables=[{"name": "items", "columns": ["title"], "rows": [["Desk"]]}],
    )

    # Far above what the call needs; removing the row in one go takes over half a minute.
    assert time.process_time() - started < 15
    (table,) = docx.Document(io.BytesIO(snapshot(fake_client)["docs/out.docx"])).tables
    assert [cell.text for row in table.rows for cell in row.cells] == ["Desk"]


# ---- long answers ----


@pytest.mark.parametrize("tool", ["excel_write_tool", "excel_fill_template_tool"])
def test_a_refusal_about_many_parts_with_long_names_stays_short(patched_storage, fake_client, tool):
    output = io.BytesIO(_sample(".xlsx"))
    with zipfile.ZipFile(output, "a", zipfile.ZIP_DEFLATED) as archive:
        for number in range(300):
            archive.writestr(f"xl/odd{number}/{'n' * 1000}.bin", b"\x01")
    path = _path_of(tool)
    seed_bytes(fake_client, path, output.getvalue())
    before = snapshot(fake_client)

    text = run_tool(tool, **ARGUMENTS[tool](path))

    assert "would be lost" in text
    assert len(text) <= 30_000
    assert 1 <= text.count("xl/odd") <= 20
    assert "n" * 101 not in text
    assert snapshot(fake_client) == before


@pytest.mark.parametrize(
    ("tool", "other_extension"),
    [("word_fill_template_tool", ".odt"), ("excel_fill_template_tool", ".ods")],
)
def test_filling_into_another_kind_of_file_is_refused_without_naming_another_tool(
    patched_storage, fake_client, tool, other_extension
):
    extension = Path(_path_of(tool)).suffix
    seed_bytes(fake_client, _path_of(tool), _sample(extension))
    before = snapshot(fake_client)

    output_path = f"docs/out{other_extension}"
    text = run_tool(tool, **{**ARGUMENTS[tool](_path_of(tool)), "output_path": output_path})

    assert f"output_path must end with {extension}" in text
    assert re.search("Word|Excel|Writer|Calc", text) is None
    assert snapshot(fake_client) == before


@pytest.mark.parametrize("tool", ["word_fill_template_tool", "excel_fill_template_tool"])
@pytest.mark.parametrize("has_output", [False, True], ids=["new-file", "existing-file"])
def test_filling_with_a_wrong_name_and_a_missing_value_writes_nothing(
    patched_storage, fake_client, tool, has_output
):
    arguments = ARGUMENTS[tool](_path_of(tool))
    seed_bytes(fake_client, _path_of(tool), _sample(Path(_path_of(tool)).suffix))
    if has_output:
        seed_bytes(fake_client, arguments["output_path"], b"old")
    before = snapshot(fake_client)

    wrong_name = [{"name": "client", "value": "Bob"}]
    text = run_tool(tool, **{**arguments, "values": wrong_name, "overwrite": True})

    assert text.startswith("Nothing was written")
    assert re.search(r"with the name client(?!,|\w)", text)
    assert re.search(r"Still without a value: name(?!,|\w)", text)
    assert snapshot(fake_client) == before


@pytest.mark.parametrize("tool", ["word_fill_template_tool", "excel_fill_template_tool"])
def test_filling_reports_a_name_too_many_when_every_placeholder_has_a_value(
    patched_storage, fake_client, tool
):
    arguments = ARGUMENTS[tool](_path_of(tool))
    seed_bytes(fake_client, _path_of(tool), _sample(Path(_path_of(tool)).suffix))

    values = [*NAME_VALUE, {"name": "zip", "value": "75001"}]
    text = run_tool(tool, **{**arguments, "values": values})

    assert re.search(r"Not in the template: zip(?!,|\w)", text)
    assert "Not filled" not in text
    assert arguments["output_path"] in snapshot(fake_client)


@pytest.mark.parametrize("tool", ["word_fill_template_tool", "excel_fill_template_tool"])
def test_the_report_on_a_template_with_many_placeholders_stays_short(
    patched_storage, fake_client, tool
):
    names = [f"placeholder_{number}" for number in range(5_000)]
    path = _path_of(tool)
    output = io.BytesIO()
    if tool in WORD_TOOLS:
        file = docx.Document()
        file.add_paragraph(" ".join(f"{{{{{name}}}}}" for name in names))
    else:
        file = openpyxl.Workbook()
        for name in names:
            file.active.append([f"{{{{{name}}}}}"])
    file.save(output)
    seed_bytes(fake_client, path, output.getvalue())

    text = run_tool(
        tool, **{**ARGUMENTS[tool](path), "values": [{"name": "placeholder_7", "value": "x"}]}
    )

    assert "Not filled: placeholder_0, placeholder_1," in text
    assert len(text) <= 30_000
    assert ARGUMENTS[tool](path)["output_path"] in snapshot(fake_client)


# ---- arguments ----


@pytest.mark.parametrize(
    ("tool", "argument"), [("word_read_tool", "limit"), ("excel_read_tool", "max_rows")]
)
def test_null_for_an_optional_argument_counts_as_not_passed(
    patched_storage, fake_client, tool, argument
):
    path = _path_of(tool)
    seed_bytes(fake_client, path, _sample(path[-5:]))

    text = run_tool(tool, file_path=path, **{argument: None})

    assert "Hello" in text
    assert text == run_tool(tool, file_path=path)


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("word_edit_tool", {"old_text": None}),
        ("word_fill_template_tool", {"values": [*NAME_VALUE, *NAME_VALUE]}),
        ("excel_fill_template_tool", {"values": [*NAME_VALUE, *NAME_VALUE]}),
        ("excel_fill_template_tool", {"values": [{"name": "name", "value": float("inf")}]}),
    ],
    ids=["null-for-a-required-one", "word-name-twice", "excel-name-twice", "infinity"],
)
def test_a_wrong_argument_is_refused_and_nothing_is_written(
    patched_storage, fake_client, tool, arguments
):
    path = _path_of(tool)
    seed_bytes(fake_client, path, _sample(path[-5:]))
    before = snapshot(fake_client)

    run_tool(tool, **{**ARGUMENTS[tool](path), **arguments})

    assert snapshot(fake_client) == before


# ---- storage refuses ----


def _path_of(tool: str) -> str:
    return "docs/file.docx" if tool in WORD_TOOLS else "docs/file.xlsx"


def _refuse_the_path(monkeypatch, _fake_client) -> None:
    monkeypatch.setenv("STORAGE_ALLOWED_PATHS", json.dumps(["elsewhere/"]))


def _refuse_writing(monkeypatch, _fake_client) -> None:
    monkeypatch.setenv("STORAGE_ALLOWED_ACTIONS", json.dumps(["read"]))


def _break_storage(monkeypatch, fake_client) -> None:
    def fail(**_kwargs):
        raise make_client_error("SlowDown")

    for operation in ("head_object", "get_object", "list_objects_v2"):
        monkeypatch.setattr(fake_client, operation, fail)


@pytest.mark.parametrize(
    ("tool", "refuse", "expected"),
    [
        pytest.param(tool, refuse, expected, id=f"{tool}-{case}")
        for case, refuse, expected in (
            ("path-not-allowed", _refuse_the_path, "is not within this flow's allowed files"),
            (
                "writing-not-allowed",
                _refuse_writing,
                "writing files needs the Files: Create and Files: Update permissions",
            ),
            ("storage-error", _break_storage, "Storage error for 'docs/"),
        )
        for tool in ARGUMENTS
        if not (case == "writing-not-allowed" and tool in READ_ONLY_TOOLS)
    ],
)
def test_a_storage_refusal_is_returned_in_the_storage_librarys_words(
    patched_storage, fake_client, monkeypatch, tool, refuse, expected
):
    path = _path_of(tool)
    seed_bytes(fake_client, path, _sample(path[-5:]))
    before = snapshot(fake_client)
    refuse(monkeypatch, fake_client)

    text = run_tool(tool, **ARGUMENTS[tool](path))

    assert expected in text
    assert snapshot(fake_client) == before


# ---- memory ----


def _call_with_little_memory(tool: str, folder: str, megabytes: int) -> None:
    """Runs in a process of its own: call the tool with `megabytes` left, print what happened.

    The small file goes first, so the libraries are loaded before the limit is set.
    """
    import resource

    client = FakeS3Client()
    storage_module.EpicStaffStorage._get_client = lambda self: client
    storage_module.EpicStaffStorage._bucket_name = lambda self: TEST_BUCKET
    path = _path_of(tool)
    seed_bytes(client, path, _sample(path[-5:]))
    small_text = run_tool(tool, **ARGUMENTS[tool](path))

    seed_bytes(client, path, (Path(folder) / "big").read_bytes())
    before = snapshot(client)
    used_kilobytes = int(re.search(r"VmData:\s+(\d+)", Path("/proc/self/status").read_text())[1])
    limit = (used_kilobytes + megabytes * 1024) * 1024
    resource.setrlimit(resource.RLIMIT_DATA, (limit, resource.RLIM_INFINITY))

    text = run_tool(tool, **ARGUMENTS[tool](path))

    is_unchanged = snapshot(client) == before
    print(json.dumps({"small": small_text, "big": text, "is_unchanged": is_unchanged}))


def _with_a_big_stylesheet(extension: str) -> bytes:
    """18 MB in one part that openpyxl unpacks in one go.

    Many small cells would use up the last byte, and then CPython 3.12 can hang: a generator
    that gets a MemoryError tries forever to make room for one small object.
    """
    comments = f"<!--{' ' * 1017}-->" * (18 * 1024)
    return edit_zip(_sample(extension), {"xl/styles.xml": lambda xml: xml + comments})


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux enforces this memory limit")
@pytest.mark.parametrize(
    ("tool", "build"),
    [
        ("word_edit_tool", _with_half_a_million_elements),
        ("excel_write_tool", _with_a_big_stylesheet),
    ],
)
def test_a_file_that_needs_too_much_memory_is_refused_and_nothing_is_written(
    tmp_path, tool, build
):
    """The process has a lower limit than the tools set, so this also shows that it stays."""
    (tmp_path / "big").write_bytes(build(_path_of(tool)[-5:]))
    code = (
        "import conftest, test_office_files as tests;"
        f"tests._call_with_little_memory({tool!r}, {str(tmp_path)!r}, megabytes=8)"
    )

    child = subprocess.run(
        [sys.executable, "-c", code],
        cwd=Path(__file__).parent,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert (child.returncode, child.stderr) == (0, "")
    result = json.loads(child.stdout)
    assert "too much memory" not in result["small"]
    assert "too much memory" in result["big"]
    assert result["is_unchanged"]


@pytest.mark.parametrize("old_text", ["Hello", "absent"], ids=["answer", "refusal"])
def test_the_memory_and_time_limits_hold_only_during_the_call(
    patched_storage, fake_client, monkeypatch, old_text
):
    resource = pytest.importorskip("resource")
    kinds = (resource.RLIMIT_DATA, resource.RLIMIT_CPU)
    seed_bytes(fake_client, "docs/file.docx", _sample(".docx"))
    during = []
    real_get_object = fake_client.get_object

    def get_object(**kwargs):
        during.append([resource.getrlimit(kind)[0] for kind in kinds])
        return real_get_object(**kwargs)

    monkeypatch.setattr(fake_client, "get_object", get_object)
    before = [resource.getrlimit(kind) for kind in kinds]
    used_seconds = time.process_time()

    try:
        run_tool("word_edit_tool", file_path="docs/file.docx", old_text=old_text, new_text="Bye")
        after = [resource.getrlimit(kind) for kind in kinds]
    finally:
        for kind, limit in zip(kinds, before, strict=True):
            resource.setrlimit(kind, limit)

    ((memory, cpu_seconds),) = during
    assert 0 < memory <= 700 * 1024 * 1024
    # 60 s more than was used at the start; the system counts whole seconds, and loading the
    # tool takes some time too.
    assert used_seconds + 60 <= cpu_seconds < used_seconds + 65
    assert after == before


def _call_with_little_cpu_time(tool: str, folder: str) -> None:
    """Runs in a process of its own: call the tool with 0.4 s left, print what happened.

    The small file goes first, so loading the libraries doesn't use up that time.
    """
    import resource
    import signal

    import epicstaff_common.office as office

    def limit():
        return resource.getrlimit(resource.RLIMIT_CPU), signal.getsignal(signal.SIGXCPU)

    client = FakeS3Client()
    storage_module.EpicStaffStorage._get_client = lambda self: client
    storage_module.EpicStaffStorage._bucket_name = lambda self: TEST_BUCKET
    path = _path_of(tool)
    seed_bytes(client, path, _sample(path[-5:]))
    small_text = run_tool(tool, **ARGUMENTS[tool](path))

    seed_bytes(client, path, (Path(folder) / "big").read_bytes())
    files, limit_before = snapshot(client), limit()
    assert office._MAX_CPU_SECONDS == 60
    office._MAX_CPU_SECONDS = 0
    # The limit is a whole second of the process's CPU time, so use up the first part of one.
    while time.process_time() % 1 < 0.6:
        pass

    text = run_tool(tool, **ARGUMENTS[tool](path))

    is_unchanged = snapshot(client) == files
    is_limit_back = limit() == limit_before
    result = {"small": small_text, "big": text}
    print(json.dumps({**result, "is_unchanged": is_unchanged, "is_limit_back": is_limit_back}))


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no limit on CPU time")
@pytest.mark.parametrize("tool", ["word_edit_tool", "excel_write_tool"])
def test_a_file_that_takes_too_much_cpu_time_is_refused_and_nothing_is_written(tmp_path, tool):
    (tmp_path / "big").write_bytes(_with_half_a_million_elements(_path_of(tool)[-5:]))
    code = (
        "import conftest, test_office_files as tests;"
        f"tests._call_with_little_cpu_time({tool!r}, {str(tmp_path)!r})"
    )

    child = subprocess.run(
        [sys.executable, "-c", code],
        cwd=Path(__file__).parent,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert (child.returncode, child.stderr) == (0, "")
    result = json.loads(child.stdout)
    assert "takes too long" not in result["small"]
    assert "takes too long" in result["big"]
    assert result["is_unchanged"]
    assert result["is_limit_back"]


# ---- nothing on stderr ----


@pytest.fixture
def printed_warnings():
    """Print warnings to stderr as a plain Python process does; pytest collects them instead."""

    def print_warning(message, category, filename, lineno, file=None, line=None):
        sys.stderr.write(warnings.formatwarning(message, category, filename, lineno, line))

    with warnings.catch_warnings():
        warnings.resetwarnings()
        for category in (DeprecationWarning, PendingDeprecationWarning, ImportWarning, ResourceWarning):
            warnings.simplefilter("ignore", category)
        warnings.showwarning = print_warning
        yield


def _docx_that_warns() -> bytes:
    """Its styles carry localized names, so looking one up by its English name can only
    match the style id, and python-docx warns about that."""
    document = docx.Document()
    document.add_paragraph("Hello {{name}}")
    for style in document.styles:
        if style.name != "Normal":
            name = style.name
            style.element.name_val = f"{name} (lokal)"
            style.element.styleId = name
    return docx_bytes(document)


def _xlsx_that_warns() -> bytes:
    return drop_default_style(_sample(".xlsx"))


def _xlsx_with_a_sparkline() -> bytes:
    return add_sparkline(_sample(".xlsx"))


@pytest.mark.parametrize(
    ("tool", "build"),
    [
        *((tool, _docx_that_warns) for tool in WORD_TOOLS),
        *((tool, _xlsx_that_warns) for tool in EXCEL_TOOLS),
        ("excel_read_tool", _xlsx_with_a_sparkline),
    ],
)
def test_library_warnings_never_reach_stderr(
    patched_storage, fake_client, printed_warnings, capfd, tool, build
):
    path = _path_of(tool)
    original = seed_bytes(fake_client, path, build())
    capfd.readouterr()

    text = run_tool(tool, **ARGUMENTS[tool](path))

    assert capfd.readouterr() == ("", "")
    # The call worked, so the file was really opened (and saved) without a warning.
    _assert_the_call_worked(fake_client, tool, text, original)
