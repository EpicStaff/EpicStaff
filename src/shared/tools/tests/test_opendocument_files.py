"""Rules shared by the eight Writer and Calc tools: which files they refuse, what they keep
in a file they change, and what they say when storage refuses them."""

import io
import json
import re
import subprocess
import sys
import time
import zipfile
from functools import cache
from pathlib import Path

import pytest
from conftest import TEST_BUCKET, storage_module
from fakes import FakeS3Client, make_client_error
from office_samples import (
    edit_zip,
    part_with_namespaces,
    recode_part,
    run_tool,
    seed_bytes,
    snapshot,
    stored_bytes,
)
from opendocument_samples import MEDIA_TYPES, ODF_NAMESPACES, odf_package, without_part

NAME_VALUE = [{"name": "name", "value": "Bob"}]

# Arguments with which each tool opens the file at `path` and succeeds on the plain sample.
WRITER_TOOLS = {
    "writer_read_tool": lambda path: {"file_path": path},
    "writer_write_tool": lambda path: {"file_path": path, "content": "More", "mode": "append"},
    "writer_edit_tool": lambda path: {"file_path": path, "old_text": "Hello", "new_text": "Bye"},
    "writer_fill_template_tool": lambda path: {
        "template_path": path,
        "output_path": "docs/out.odt",
        "values": NAME_VALUE,
    },
    "writer_comment_tool": lambda path: {"file_path": path, "text": "Hello", "comment": "Check"},
}
CALC_TOOLS = {
    "calc_read_tool": lambda path: {"file_path": path},
    "calc_write_tool": lambda path: {"file_path": path, "rows": [["new", "1"]]},
    "calc_fill_template_tool": lambda path: {
        "template_path": path,
        "output_path": "docs/out.ods",
        "values": NAME_VALUE,
    },
}
ARGUMENTS = {**WRITER_TOOLS, **CALC_TOOLS}
READING_TOOLS = ["writer_read_tool", "calc_read_tool"]
FILLING_TOOLS = ["writer_fill_template_tool", "calc_fill_template_tool"]
WRITING_TOOLS = [tool for tool in ARGUMENTS if tool not in READING_TOOLS]


def _extension_of(tool: str) -> str:
    return ".odt" if tool in WRITER_TOOLS else ".ods"


def _path_of(tool: str) -> str:
    return f"docs/file{_extension_of(tool)}"


BODIES = {
    ".odt": "<text:p>Hello {{name}}</text:p>",
    ".ods": '<table:table table:name="Data"><table:table-column table:number-columns-repeated="2"/>'
    '<table:table-row><table:table-cell office:value-type="string"><text:p>Hello</text:p>'
    '</table:table-cell><table:table-cell office:value-type="string"><text:p>{{name}}</text:p>'
    "</table:table-cell></table:table-row></table:table>",
}


@cache
def _sample(extension: str) -> bytes:
    return odf_package(extension, BODIES[extension])


# ---- files the tools refuse ----


@cache
def _unpacks_to_over_50_mb(extension: str) -> bytes:
    padding = b" " * (26 * 1024 * 1024)
    return odf_package(
        extension, BODIES[extension], extra_parts={"one.bin": padding, "two.bin": padding}
    )


@cache
def _with_over_20_mb_of_xml(extension: str) -> bytes:
    padding = b"<empty/>" + b" " * (11 * 1024 * 1024)
    parts = {"Object 1/content.xml": padding, "Object 1/styles.xml": padding}
    return odf_package(extension, BODIES[extension], extra_parts=parts)


def _with_empty_elements(extension: str, count: int, **arguments) -> bytes:
    """The sample plus `count` empty paragraphs, or rows and cells, of about 20 bytes each."""
    row = f"<table:table-row>{'<table:table-cell/>' * 9}</table:table-row>"
    body = {
        ".odt": BODIES[".odt"] + "<text:p/>" * count,
        ".ods": BODIES[".ods"].replace("</table:table>", row * (count // 10) + "</table:table>"),
    }[extension]
    return odf_package(extension, body, **arguments)


@cache
def _with_over_a_million_elements(extension: str) -> bytes:
    """510,000 elements in the text and 510,000 in another part; under 20 MB of XML."""
    other_part = b"<a>" + b"<b/>" * 510_000 + b"</a>"
    return _with_empty_elements(
        extension, 510_000, extra_parts={"Object 1/content.xml": other_part}
    )


def _with_a_huge_space(extension: str) -> bytes:
    """One small element that stands for one space more than the limit."""
    spaces = '<text:s text:c="100001"/>'
    return odf_package(extension, BODIES[extension].replace("Hello", f"Hello{spaces}"))


def _of_the_other_kind(extension: str) -> bytes:
    return _sample({".odt": ".ods", ".ods": ".odt"}[extension])


def _with_the_body_of_the_other_kind(extension: str) -> bytes:
    """Its media type is right, but the content isn't what that promises."""
    own, other = {
        ".odt": ("office:text", "office:spreadsheet"),
        ".ods": ("office:spreadsheet", "office:text"),
    }[extension]
    return edit_zip(_sample(extension), {"content.xml": lambda xml: xml.replace(own, other)})


def _with_a_wrong_count(extension: str) -> bytes:
    wrong = '<table:table-row table:number-rows-repeated="many">'
    return odf_package(extension, BODIES[extension].replace("<table:table-row>", wrong))


def _nested_too_deep(extension: str) -> bytes:
    """300 levels, more than the tools can walk through."""
    whole, tag = {
        ".odt": ("Hello", "text:span"),
        ".ods": (
            re.search("<table:table-row>.*</table:table-row>", BODIES[".ods"])[0],
            "table:table-row-group",
        ),
    }[extension]
    nested = f"<{tag}>" * 300 + whole + f"</{tag}>" * 300
    return odf_package(extension, BODIES[extension].replace(whole, nested))


def _with_cut_off_xml(extension: str) -> bytes:
    """The cut comes after the first text, so a tool that streams the file has read that."""
    return edit_zip(_sample(extension), {"content.xml": lambda xml: xml[: xml.index("{{name}}")]})


def _with_an_entity(extension: str) -> bytes:
    doctype = '<!DOCTYPE office:document-content [<!ENTITY name "text">]>'
    return edit_zip(
        _sample(extension),
        {
            "content.xml": lambda xml: xml.replace(
                "<office:document-content", f"{doctype}<office:document-content", 1
            )
        },
    )


ENCRYPTION = (
    '<manifest:encryption-data><manifest:algorithm manifest:algorithm-name="{algorithm}" '
    'manifest:initialisation-vector="CNBQs1xjVXue09Et"/></manifest:encryption-data>'
)


def _password_protected(extension: str) -> bytes:
    """What LibreOffice writes since version 24.8: the whole file is one encrypted part."""
    manifest = (
        f'<manifest:manifest xmlns:manifest="{ODF_NAMESPACES["manifest"]}" manifest:version="1.4">'
        '<manifest:file-entry manifest:full-path="encrypted-package" manifest:size="6215" '
        f'manifest:media-type="{MEDIA_TYPES[extension]}">'
        f"{ENCRYPTION.format(algorithm='http://www.w3.org/2009/xmlenc11#aes256-gcm')}"
        "</manifest:file-entry></manifest:manifest>"
    )
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("mimetype", MEDIA_TYPES[extension])
        archive.writestr("encrypted-package", bytes(range(256)) * 24)
        archive.writestr("META-INF/manifest.xml", manifest)
    return output.getvalue()


def _password_protected_the_old_way(extension: str) -> bytes:
    """Every part is encrypted on its own, and the manifest tells how."""
    content = odf_package(
        extension, "", extra_parts={"content.xml": bytes(range(255, -1, -1)) * 24}
    )
    encryption = ENCRYPTION.format(algorithm="http://www.w3.org/2001/04/xmlenc#aes256-cbc")
    return edit_zip(
        content,
        {
            "META-INF/manifest.xml": lambda xml: re.sub(
                r'(full-path="content.xml"[^>]*)/>',
                rf'\1 manifest:size="6144">{encryption}</manifest:file-entry>',
                xml,
            )
        },
    )


# case -> (extension of the path, stored file or None, parts of the text)
WRITER_CASES = {
    "wrong-extension": (".txt", _sample, ["is not an .odt file"]),
    **{
        f"convertible{extension}": (extension, _sample, ["is not an .odt file", "Save it as .odt"])
        for extension in (".ott", ".fodt", ".sxw", ".doc")
    },
    "convertible.docx": (".docx", _sample, ["is not an .odt file", "Save it as .odt", "Word"]),
    "calc-file": (".ods", _sample, ["is not an .odt file", "Use the Calc tools"]),
    "a-huge-space": (None, _with_a_huge_space, ["can't be opened"]),
}
CALC_CASES = {
    "wrong-extension": (".txt", _sample, ["is not an .ods file"]),
    **{
        f"convertible{extension}": (extension, _sample, ["is not an .ods file", "Save it as .ods"])
        for extension in (".ots", ".fods", ".sxc", ".xls")
    },
    "convertible.xlsx": (".xlsx", _sample, ["is not an .ods file", "Save it as .ods", "Excel"]),
    "writer-file": (".odt", _sample, ["is not an .ods file", "Use the Writer tools"]),
    "a-count-that-is-no-number": (None, _with_a_wrong_count, ["can't be opened"]),
}
SHARED_CASES = {
    "missing": (None, None, ["File not found: {path}"]),
    "over-10-mb": (None, _sample, ["10 MB"]),
    "unpacks-to-over-50-mb": (None, _unpacks_to_over_50_mb, ["50 MB"]),
    "over-20-mb-of-xml": (None, _with_over_20_mb_of_xml, ["20 MB"]),
    "over-a-million-elements": (None, _with_over_a_million_elements, ["1,000,000"]),
    "other-kind-of-file": (None, _of_the_other_kind, ["can't be opened"]),
    "other-kind-by-its-manifest": (
        None,
        lambda extension: without_part(_of_the_other_kind(extension), "mimetype"),
        ["can't be opened"],
    ),
    "body-of-the-other-kind": (None, _with_the_body_of_the_other_kind, ["can't be opened"]),
    "not-a-zip": (None, lambda _extension: b"just text", ["can't be opened"]),
    "cut-off-xml": (None, _with_cut_off_xml, ["can't be opened"]),
    "password-protected": (None, _password_protected, ["can't be opened"]),
    "password-protected-the-old-way": (
        None,
        _password_protected_the_old_way,
        ["can't be opened"],
    ),
    "an-entity": (None, _with_an_entity, ["can't be opened"]),
    "nested-too-deep": (None, _nested_too_deep, ["can't be opened"]),
}
NOT_REFUSED = {
    # It makes a new spreadsheet when the file is missing.
    ("calc_write_tool", "missing"),
    # It streams the file instead of parsing it whole.
    ("calc_read_tool", "over-20-mb-of-xml"),
    ("calc_read_tool", "over-a-million-elements"),
}
# These extensions go through one table, so one tool of each kind is enough for most of them.
FOR_EVERY_TOOL = {"convertible.ott", "convertible.ots"}
ONE_OF_EACH_KIND = ("writer_edit_tool", "calc_write_tool")
REFUSALS = [
    pytest.param(tool, case, *definition, id=f"{tool}-{case}")
    for tools, own_cases in ((WRITER_TOOLS, WRITER_CASES), (CALC_TOOLS, CALC_CASES))
    for tool in tools
    for case, definition in {**own_cases, **SHARED_CASES}.items()
    if (tool, case) not in NOT_REFUSED
    and (not case.startswith("convertible") or case in FOR_EVERY_TOOL or tool in ONE_OF_EACH_KIND)
]


@pytest.mark.parametrize(("tool", "case", "extension", "build", "expected"), REFUSALS)
def test_a_file_the_tool_cannot_work_with_is_refused_and_nothing_is_written(
    patched_storage, fake_client, monkeypatch, tool, case, extension, build, expected
):
    path = f"docs/file{extension or _extension_of(tool)}"
    if build is not None:
        seed_bytes(fake_client, path, build(_extension_of(tool)))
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


@pytest.mark.parametrize("build", [_with_over_20_mb_of_xml, _with_over_a_million_elements])
def test_the_xml_limits_spare_calc_read_because_it_streams(patched_storage, fake_client, build):
    seed_bytes(fake_client, "docs/file.ods", build(".ods"))

    assert "Hello" in run_tool("calc_read_tool", file_path="docs/file.ods")


@pytest.mark.parametrize("tool", READING_TOOLS)
def test_a_file_without_a_mimetype_part_is_known_by_its_manifest(
    patched_storage, fake_client, tool
):
    seed_bytes(fake_client, _path_of(tool), without_part(_sample(_extension_of(tool)), "mimetype"))

    assert "Hello" in run_tool(tool, **ARGUMENTS[tool](_path_of(tool)))


# ---- namespaces, encodings and removed elements ----


@pytest.mark.parametrize("tool", ONE_OF_EACH_KIND)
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
    part = part_with_namespaces(declarations, elements).encode()
    extension = _extension_of(tool)
    content = odf_package(extension, BODIES[extension], extra_parts={"Object 1/content.xml": part})
    original = seed_bytes(fake_client, path, content)

    text = run_tool(tool, **ARGUMENTS[tool](path))

    assert ("declares too many XML namespaces" in text) == is_refused
    assert (stored_bytes(fake_client, path) == original) == is_refused


@pytest.mark.parametrize("tool", ONE_OF_EACH_KIND)
@pytest.mark.parametrize(
    ("encoding", "is_refused"), [("utf-7", True), ("utf-8-sig", False), ("utf-16", False)]
)
def test_only_an_encoding_that_can_hide_an_entity_is_refused(
    patched_storage, fake_client, tool, encoding, is_refused
):
    path = _path_of(tool)
    content = recode_part(_sample(_extension_of(tool)), "content.xml", encoding)
    original = seed_bytes(fake_client, path, content)

    text = run_tool(tool, **ARGUMENTS[tool](path))

    assert ("can't be opened" in text) == is_refused
    assert (stored_bytes(fake_client, path) == original) == is_refused


@pytest.mark.parametrize("tool", ONE_OF_EACH_KIND)
def test_a_picture_in_an_older_encoding_is_accepted(patched_storage, fake_client, tool):
    path, extension = _path_of(tool), _extension_of(tool)
    svg = '<svg xmlns="http://www.w3.org/2000/svg"><title>Café</title></svg>'.encode()
    content = odf_package(extension, BODIES[extension], extra_parts={"Pictures/logo.svg": svg})
    original = seed_bytes(
        fake_client, path, recode_part(content, "Pictures/logo.svg", "iso-8859-1")
    )

    run_tool(tool, **ARGUMENTS[tool](path))

    assert stored_bytes(fake_client, path) != original


FILLING = 400_000


def _writer_file_with_a_big_row() -> bytes:
    shapes = f"<draw:g>{'<draw:g/>' * FILLING}</draw:g>"
    return odf_package(
        ".odt",
        '<table:table table:name="Items"><table:table-column/><table:table-row><table:table-cell>'
        f"<text:p>{{{{items.title}}}}{shapes}</text:p>"
        "</table:table-cell></table:table-row></table:table>",
    )


def _calc_file_with_a_big_cell() -> bytes:
    text = f"Hello{'<text:line-break/>' * FILLING}"
    return odf_package(".ods", BODIES[".ods"].replace("Hello", text))


@pytest.mark.parametrize(
    ("tool", "arguments", "build", "output"),
    [
        (
            "writer_fill_template_tool",
            {
                "template_path": "docs/file.odt",
                "output_path": "docs/out.odt",
                "values": [],
                "tables": [{"name": "items", "columns": ["title"], "rows": [["Desk"]]}],
            },
            _writer_file_with_a_big_row,
            "docs/out.odt",
        ),
        (
            "calc_write_tool",
            {
                "file_path": "docs/file.ods",
                "rows": [["Desk"]],
                "start_cell": "A1",
                "overwrite": True,
            },
            _calc_file_with_a_big_cell,
            "docs/file.ods",
        ),
    ],
    ids=["writer-fill", "calc-write"],
)
def test_very_many_elements_are_removed_fast(
    patched_storage, fake_client, tool, arguments, build, output
):
    seed_bytes(fake_client, _path_of(tool), build())
    started = time.process_time()

    run_tool(tool, **arguments)

    # Far above what the call needs; removing the elements in one go takes over half a minute.
    assert time.process_time() - started < 15
    with zipfile.ZipFile(io.BytesIO(stored_bytes(fake_client, output))) as package:
        assert b">Desk<" in package.read("content.xml")


# ---- storage refuses ----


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
        for case, refuse, expected, tools in (
            (
                "path-not-allowed",
                _refuse_the_path,
                "is not within this flow's allowed files",
                ARGUMENTS,
            ),
            (
                "writing-not-allowed",
                _refuse_writing,
                "writing files needs the Files: Create and Files: Update permissions",
                WRITING_TOOLS,
            ),
            ("storage-error", _break_storage, "Storage error for 'docs/", ARGUMENTS),
        )
        for tool in tools
    ],
)
def test_a_storage_refusal_is_returned_in_the_storage_librarys_words(
    patched_storage, fake_client, monkeypatch, tool, refuse, expected
):
    path = _path_of(tool)
    seed_bytes(fake_client, path, _sample(_extension_of(tool)))
    before = snapshot(fake_client)
    refuse(monkeypatch, fake_client)

    text = run_tool(tool, **ARGUMENTS[tool](path))

    assert expected in text
    assert snapshot(fake_client) == before


# ---- what a changed file keeps ----

OTHER_PARTS = {
    "Configurations2/": b"",
    "manifest.rdf": b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"/>\n',
    "Basic/script-lc.xml": b'<library:libraries xmlns:library="http://openoffice.org/2000/library">'
    b'<library:library library:name="Standard" library:link="false"/></library:libraries>',
    "Basic/Standard/script-lb.xml": b'<library:library library:name="Standard" '
    b'xmlns:library="http://openoffice.org/2000/library" library:readonly="false">'
    b'<library:element library:name="Module1"/></library:library>',
    "Basic/Standard/Module1.xml": b'<script:module script:name="Module1" script:language="StarBasic" '
    b'xmlns:script="http://openoffice.org/2000/script">Sub Main\r\nEnd Sub</script:module>',
    "Pictures/photo.png": b"\x89PNG\r\n\x1a\n" + bytes(range(256)),
    "unknown/part.bin": b"\x00\xff<text:p>" + bytes(100),
}


@pytest.mark.parametrize("tool", WRITING_TOOLS)
def test_a_changed_file_keeps_every_other_part_byte_for_byte(patched_storage, fake_client, tool):
    path, extension = _path_of(tool), _extension_of(tool)
    original = seed_bytes(
        fake_client, path, odf_package(extension, BODIES[extension], extra_parts=OTHER_PARTS)
    )

    run_tool(tool, **ARGUMENTS[tool](path))

    changed = stored_bytes(fake_client, ARGUMENTS[tool](path).get("output_path", path))
    with (
        zipfile.ZipFile(io.BytesIO(original)) as before,
        zipfile.ZipFile(io.BytesIO(changed)) as after,
    ):
        assert after.namelist() == before.namelist()
        assert after.infolist()[0].filename == "mimetype"
        assert after.infolist()[0].compress_type == zipfile.ZIP_STORED
        different = {name for name in before.namelist() if after.read(name) != before.read(name)}
    # Append may have to add a style that the document lacks.
    may_differ = {"styles.xml"} if tool == "writer_write_tool" else set()
    assert different - may_differ == {"content.xml"}


@pytest.mark.parametrize("tool", WRITING_TOOLS)
def test_a_changed_file_without_a_mimetype_part_gets_one(patched_storage, fake_client, tool):
    path, extension = _path_of(tool), _extension_of(tool)
    seed_bytes(fake_client, path, without_part(_sample(extension), "mimetype"))

    run_tool(tool, **ARGUMENTS[tool](path))

    changed = stored_bytes(fake_client, ARGUMENTS[tool](path).get("output_path", path))
    with zipfile.ZipFile(io.BytesIO(changed)) as package:
        first = package.infolist()[0]
        assert (first.filename, first.compress_type) == ("mimetype", zipfile.ZIP_STORED)
        assert package.read("mimetype") == MEDIA_TYPES[extension].encode()
        assert package.namelist().count("mimetype") == 1


@cache
def _signed(extension: str) -> bytes:
    signatures = (
        b'<document-signatures xmlns="urn:oasis:names:tc:opendocument:xmlns:digitalsignature:1.0" '
        b'version="1.4"/>'
    )
    return odf_package(
        extension,
        BODIES[extension],
        extra_parts={"META-INF/documentsignatures.xml": signatures},
    )


@pytest.mark.parametrize("tool", WRITING_TOOLS)
def test_a_signed_file_is_never_changed(patched_storage, fake_client, tool):
    path = _path_of(tool)
    seed_bytes(fake_client, path, _signed(_extension_of(tool)))
    before = snapshot(fake_client)

    text = run_tool(tool, **ARGUMENTS[tool](path))

    assert "is signed" in text
    assert snapshot(fake_client) == before


@pytest.mark.parametrize("tool", READING_TOOLS)
def test_a_signed_file_can_be_read(patched_storage, fake_client, tool):
    seed_bytes(fake_client, _path_of(tool), _signed(_extension_of(tool)))

    assert "Hello" in run_tool(tool, **ARGUMENTS[tool](_path_of(tool)))


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("writer_write_tool", {"file_path": "docs/signed.odt", "mode": "replace"}),
        ("writer_fill_template_tool", {"output_path": "docs/signed.odt", "overwrite": True}),
        ("calc_fill_template_tool", {"output_path": "docs/signed.ods", "overwrite": True}),
    ],
)
def test_a_signed_file_can_be_replaced_on_purpose(patched_storage, fake_client, tool, arguments):
    extension = _extension_of(tool)
    seed_bytes(fake_client, _path_of(tool), _sample(extension))
    seed_bytes(fake_client, f"docs/signed{extension}", _signed(extension))

    run_tool(tool, **{**ARGUMENTS[tool](_path_of(tool)), **arguments})

    replaced = stored_bytes(fake_client, f"docs/signed{extension}")
    with zipfile.ZipFile(io.BytesIO(replaced)) as package:
        assert "META-INF/documentsignatures.xml" not in package.namelist()
        content = package.read("content.xml").decode()
    assert ("More" if tool == "writer_write_tool" else "Bob") in content
    assert "{{name}}" not in content


# ---- filling a template ----


@pytest.mark.parametrize("tool", FILLING_TOOLS)
@pytest.mark.parametrize(
    ("output", "overwrite", "expected"),
    [
        ("docs/file", True, "must differ"),
        ("/docs/file", True, "must differ"),
        ("docs/existing", False, "already exists"),
    ],
    ids=["the-template", "the-template-with-a-slash", "an-existing-file"],
)
def test_filling_a_template_never_overwrites_it_or_an_unnamed_existing_file(
    patched_storage, fake_client, tool, output, overwrite, expected
):
    extension = _extension_of(tool)
    for name in ("file", "existing"):
        seed_bytes(fake_client, f"docs/{name}{extension}", _sample(extension))
    before = snapshot(fake_client)

    text = run_tool(
        tool,
        template_path=_path_of(tool),
        output_path=f"{output}{extension}",
        values=NAME_VALUE,
        overwrite=overwrite,
    )

    assert expected in text
    assert snapshot(fake_client) == before


@pytest.mark.parametrize("tool", FILLING_TOOLS)
def test_filling_a_template_replaces_an_existing_file_with_overwrite(
    patched_storage, fake_client, tool
):
    path, extension = _path_of(tool), _extension_of(tool)
    template = seed_bytes(fake_client, path, _sample(extension))
    seed_bytes(fake_client, f"docs/existing{extension}", b"old")

    run_tool(
        tool,
        template_path=path,
        output_path=f"docs/existing{extension}",
        values=NAME_VALUE,
        overwrite=True,
    )

    with zipfile.ZipFile(
        io.BytesIO(stored_bytes(fake_client, f"docs/existing{extension}"))
    ) as file:
        content = file.read("content.xml").decode()
    assert "Bob" in content
    assert "{{name}}" not in content
    assert stored_bytes(fake_client, path) == template


@pytest.mark.parametrize(
    ("tool", "other_extension"),
    [("writer_fill_template_tool", ".docx"), ("calc_fill_template_tool", ".xlsx")],
)
def test_filling_into_another_kind_of_file_is_refused_without_naming_another_tool(
    patched_storage, fake_client, tool, other_extension
):
    extension = _extension_of(tool)
    seed_bytes(fake_client, _path_of(tool), _sample(extension))
    before = snapshot(fake_client)

    output_path = f"docs/out{other_extension}"
    text = run_tool(tool, **{**ARGUMENTS[tool](_path_of(tool)), "output_path": output_path})

    assert f"output_path must end with {extension}" in text
    assert re.search("Word|Excel|Writer|Calc", text) is None
    assert snapshot(fake_client) == before


@pytest.mark.parametrize("tool", FILLING_TOOLS)
@pytest.mark.parametrize("has_output", [False, True], ids=["new-file", "existing-file"])
def test_filling_with_a_wrong_name_and_a_missing_value_writes_nothing(
    patched_storage, fake_client, tool, has_output
):
    arguments = ARGUMENTS[tool](_path_of(tool))
    seed_bytes(fake_client, _path_of(tool), _sample(_extension_of(tool)))
    if has_output:
        seed_bytes(fake_client, arguments["output_path"], b"old")
    before = snapshot(fake_client)

    wrong_name = [{"name": "client", "value": "Bob"}]
    text = run_tool(tool, **{**arguments, "values": wrong_name, "overwrite": True})

    assert text.startswith("Nothing was written")
    assert re.search(r"with the name client(?!,|\w)", text)
    assert re.search(r"Still without a value: name(?!,|\w)", text)
    assert snapshot(fake_client) == before


@pytest.mark.parametrize("tool", FILLING_TOOLS)
def test_filling_reports_a_name_too_many_when_every_placeholder_has_a_value(
    patched_storage, fake_client, tool
):
    arguments = ARGUMENTS[tool](_path_of(tool))
    seed_bytes(fake_client, _path_of(tool), _sample(_extension_of(tool)))

    values = [*NAME_VALUE, {"name": "zip", "value": "75001"}]
    text = run_tool(tool, **{**arguments, "values": values})

    assert re.search(r"Not in the template: zip(?!,|\w)", text)
    assert "Not filled" not in text
    assert arguments["output_path"] in snapshot(fake_client)


@pytest.mark.parametrize("tool", FILLING_TOOLS)
def test_the_report_on_a_template_with_many_placeholders_stays_short(
    patched_storage, fake_client, tool
):
    placeholders = " ".join(f"{{{{placeholder_{number}}}}}" for number in range(5_000))
    extension = _extension_of(tool)
    body = BODIES[extension].replace("{{name}}", placeholders)
    seed_bytes(fake_client, _path_of(tool), odf_package(extension, body))

    text = run_tool(
        tool,
        **{
            **ARGUMENTS[tool](_path_of(tool)),
            "values": [{"name": "placeholder_7", "value": "x"}],
        },
    )

    assert "Not filled: placeholder_0, placeholder_1," in text
    assert len(text) <= 30_000
    assert f"docs/out{extension}" in snapshot(fake_client)


# ---- memory and time ----


def _call_with_little_left(what: str, tool: str, folder: str) -> None:
    """Runs in a process of its own: call the tool with 32 MB or 0.05 s left, print what happened.

    The small file goes first, so the libraries are loaded before the limit is set.
    """
    import resource

    from epicstaff_common import office

    client = FakeS3Client()
    storage_module.EpicStaffStorage._get_client = lambda self: client
    storage_module.EpicStaffStorage._bucket_name = lambda self: TEST_BUCKET
    path = _path_of(tool)
    seed_bytes(client, path, _sample(_extension_of(tool)))
    small_text = run_tool(tool, **ARGUMENTS[tool](path))

    seed_bytes(client, path, (Path(folder) / "big").read_bytes())
    before = snapshot(client)
    if what == "memory":
        status = Path("/proc/self/status").read_text()
        used_kilobytes = int(re.search(r"VmData:\s+(\d+)", status)[1])
        limit = (used_kilobytes + 32 * 1024) * 1024
        resource.setrlimit(resource.RLIMIT_DATA, (limit, resource.RLIM_INFINITY))
    else:
        assert office._MAX_CPU_SECONDS == 60
        office._MAX_CPU_SECONDS = 0
        # The limit is a whole second of the process's CPU time, so use up the most of one.
        # Only reading and saving the XML of the big file takes several times what is left.
        while time.process_time() % 1 < 0.95:
            pass

    text = run_tool(tool, **ARGUMENTS[tool](path))

    is_unchanged = snapshot(client) == before
    print(json.dumps({"small": small_text, "big": text, "is_unchanged": is_unchanged}))


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux enforces these limits")
@pytest.mark.parametrize("tool", ONE_OF_EACH_KIND)
@pytest.mark.parametrize(
    ("what", "refusal"), [("memory", "too much memory"), ("time", "takes too long")]
)
def test_a_file_that_needs_too_much_memory_or_time_is_refused_and_nothing_is_written(
    tmp_path, tool, what, refusal
):
    (tmp_path / "big").write_bytes(_with_empty_elements(_extension_of(tool), 900_000))
    code = (
        "import conftest, test_opendocument_files as tests;"
        f"tests._call_with_little_left({what!r}, {tool!r}, {str(tmp_path)!r})"
    )

    child = subprocess.run(
        [sys.executable, "-c", code],
        cwd=Path(__file__).parent,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )

    assert (child.returncode, child.stderr) == (0, "")
    result = json.loads(child.stdout)
    assert refusal not in result["small"]
    assert refusal in result["big"]
    assert result["is_unchanged"]
