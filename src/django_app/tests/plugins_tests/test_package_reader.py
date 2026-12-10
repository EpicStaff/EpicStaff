"""Package caps and path rules, as Django applies them to an upload."""

import io
import json
import re
import secrets
import stat
import unicodedata
import zipfile

import pytest
from plugins.exceptions import InvalidPluginError
from plugins.packages.package_reader import read_uploaded_package

from tests.plugins_tests.package_builder import (
    APP_JS,
    ICON_SVG,
    MENU_ICON_PNG,
    MENU_ICON_SVG,
    PNG_ICON,
    build_package,
    contents_for,
    menu_manifest,
    sample_files,
    sample_manifest,
    set_entry_flag,
)


def _locs(data: bytes) -> list[str]:
    with pytest.raises(InvalidPluginError) as raised:
        read_uploaded_package(io.BytesIO(data))
    return [loc for loc, messages in raised.value.detail.items() for _ in messages]


def _read(data: bytes):
    return read_uploaded_package(io.BytesIO(data))


def _with_file(path: str, data: bytes, manifest=None) -> bytes:
    """A package holding an extra, properly listed file."""
    files = {**sample_files(manifest), path: data}
    return build_package(files, manifest=manifest)


def _zip_entry(path: str, mode: int) -> zipfile.ZipInfo:
    entry = zipfile.ZipInfo(path)
    entry.create_system = 3
    entry.external_attr = mode << 16
    return entry


def _without_contents_json() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path, content in sample_files().items():
            archive.writestr(path, content)
    return buffer.getvalue()


def _without_manifest() -> bytes:
    files = sample_files()
    del files["manifest.json"]
    return build_package(files, contents=contents_for(files))


def _bzip2_entry() -> bytes:
    entry = zipfile.ZipInfo("spa/data.js")
    entry.compress_type = zipfile.ZIP_BZIP2
    return build_package(raw_entries=[(entry, b"x")])


def _without_spa_section() -> bytes:
    manifest = sample_manifest()
    del manifest["spa"]
    return build_package(manifest=manifest)


def _menu_icon_missing() -> bytes:
    manifest = menu_manifest()
    files = {path: data for path, data in sample_files(manifest).items() if path != "icons/places.png"}
    return build_package(files, manifest=manifest)


def _too_many_menu_icons() -> bytes:
    manifest = menu_manifest(
        [{"label": f"Page {index}", "path": f"/page-{index}", "icon": f"icons/page-{index}.svg"} for index in range(12)]
    )
    return _with_file("icons/page-12.svg", MENU_ICON_SVG, manifest)


def _big_menu_icon() -> bytes:
    filler = secrets.token_hex(9 * 1024).encode()
    manifest = menu_manifest()
    big = MENU_ICON_SVG.replace(b"</svg>", b"<!--" + filler + b"--></svg>")
    return build_package({**sample_files(manifest), "icons/forecast.svg": big}, manifest=manifest)


def _big_icon() -> bytes:
    filler = secrets.token_hex(33 * 1024).encode()
    return build_package({**sample_files(), "icon.svg": ICON_SVG.replace(b"</svg>", b"<!--" + filler + b"--></svg>")})


def _png_icon_that_is_a_gif() -> bytes:
    manifest = sample_manifest(icon="icon.png")
    return build_package({**sample_files(manifest), "icon.png": b"GIF89a"}, manifest=manifest)


def _too_many_entries() -> bytes:
    return build_package({**sample_files(), **{f"spa/{index}.js": b"" for index in range(10_000)}})


def _too_many_spa_files() -> bytes:
    return build_package({**sample_files(), **{f"spa/chunk-{index}.js": f"// {index}".encode() for index in range(2000)}})


def _contents_with_a_missing_file() -> bytes:
    files = sample_files()
    return build_package(files, contents=contents_for({**files, "spa/missing.js": b"x"}))


def _contents_with_a_wrong_size() -> bytes:
    files = sample_files()
    contents = contents_for(files).replace(b'"size":%d' % len(APP_JS), b'"size":%d' % (len(APP_JS) + 1))
    return build_package(files, contents=contents)


def _contents_with_a_wrong_sha256() -> bytes:
    files = sample_files()
    contents = contents_for(files)
    files["spa/assets/app.js"] = APP_JS.replace(b"Weather", b"Wxather")
    return build_package(files, contents=contents)


def _contents_unsorted() -> bytes:
    files = sample_files()
    document = json.loads(contents_for(files))
    document["files"].reverse()
    return build_package(files, contents=json.dumps(document, sort_keys=True, separators=(",", ":")).encode())


def _contents_indented() -> bytes:
    files = sample_files()
    return build_package(files, contents=json.dumps(json.loads(contents_for(files)), indent=2).encode())


def _contents_with_a_trailing_newline() -> bytes:
    files = sample_files()
    return build_package(files, contents=contents_for(files) + b"\n")


def _contents_of_another_plugin_and_version() -> bytes:
    files = sample_files()
    return build_package(files, contents=contents_for(files, "forecast", "9.9.9"))


REJECTED = [
    ("not a zip", lambda: b"not a zip", ["package"]),
    ("more than 10000 entries", _too_many_entries, ["package"]),
    ("over 1 MiB and expands over 100x", lambda: _with_file("spa/zeros.bin", bytes(2 * 1024 * 1024)), ["package.spa/zeros.bin"]),
    ("more than 2000 spa files", _too_many_spa_files, ["package.spa"]),
    ("differing case", lambda: build_package(unlisted={"spa/Index.html": b"x"}), ["package.spa/Index.html"]),
    ("symbolic link", lambda: build_package(raw_entries=[(_zip_entry("spa/passwd", stat.S_IFLNK | 0o777), b"/etc/passwd")]), ["package.spa/passwd"]),
    ("special file", lambda: build_package(raw_entries=[(_zip_entry("spa/pipe", stat.S_IFIFO | 0o644), b"")]), ["package.spa/pipe"]),
    ("encrypted", lambda: set_entry_flag(build_package(unlisted={"spa/secret.js": b"x"}), "spa/secret.js", 0x1), ["package.spa/secret.js"]),
    ("bzip2 compression", _bzip2_entry, ["package.spa/data.js"]),
    ("unlisted file", lambda: build_package(unlisted={"spa/extra.js": b"x"}), ["package.spa/extra.js"]),
    ("listed file missing", _contents_with_a_missing_file, [r"contents\.files\[\d+\]"]),
    ("size mismatch", _contents_with_a_wrong_size, [r"contents\.files\[\d+\]\.size"]),
    ("sha256 mismatch", _contents_with_a_wrong_sha256, [r"contents\.files\[\d+\]\.sha256"]),
    ("contents indented", _contents_indented, ["contents"]),
    ("contents trailing newline", _contents_with_a_trailing_newline, ["contents"]),
    ("contents unsorted", _contents_unsorted, ["contents.files"]),
    ("contents of another id and version", _contents_of_another_plugin_and_version, ["contents.plugin_id", "contents.version"]),
    ("manifest.json missing", _without_manifest, ["package"]),
    ("CONTENTS.json missing", _without_contents_json, ["package"]),
    ("file outside the layout", lambda: _with_file("notes.txt", b"x"), ["package.notes.txt"]),
    ("spa files without spa section", _without_spa_section, ["package.spa/index.html"]),
    ("spa entry missing", lambda: build_package(manifest=sample_manifest(spa={"entry": "app.html"})), ["manifest.spa.entry"]),
    ("icon over 64 KB", _big_icon, ["package.icon.svg"]),
    ("png icon that is not a png", _png_icon_that_is_a_gif, ["package.icon.png"]),
    ("icon the manifest does not name", lambda: _with_file("icon.png", PNG_ICON), ["package.icon.png"]),
    ("invalid manifest id", lambda: build_package(manifest=sample_manifest(id="Weather!")), ["manifest.id"]),
    ("menu icon missing", _menu_icon_missing, [r"manifest\.spa\.navigation\[1\]\.icon"]),
    ("file under icons the menu does not name", lambda: _with_file("icons/unused.svg", MENU_ICON_SVG, menu_manifest()), ["package.icons/unused.svg"]),
    ("menu icon over 16 KB", _big_menu_icon, ["package.icons/forecast.svg"]),
    ("more than 12 menu icons", _too_many_menu_icons, ["package.icons"]),
]


def test_a_valid_package_is_read():
    package = _read(build_package())

    assert package.manifest.id == "weather"
    assert package.icon == ICON_SVG
    assert package.icon_media_type == "image/svg+xml"
    assert [file.path for file in package.spa_files] == ["spa/assets/app.js", "spa/index.html"]
    assert package.summary.spa_file_count == 2
    assert package.summary.spa_bytes == len(APP_JS) + len(sample_files()["spa/index.html"])


def test_directory_entries_are_ignored():
    directory = _zip_entry("spa/assets/", stat.S_IFDIR | 0o755)

    assert _read(build_package(raw_entries=[(directory, b"")])).summary.spa_file_count == 2


def test_a_png_icon_is_read():
    manifest = sample_manifest(icon="icon.png")

    package = _read(build_package({**sample_files(manifest), "icon.png": PNG_ICON}, manifest=manifest))

    assert package.icon_media_type == "image/png"


def test_a_package_with_a_menu_is_read_with_the_icons_it_names():
    package = _read(build_package(manifest=menu_manifest()))

    assert dict(package.navigation_icons) == {"icons/forecast.svg": MENU_ICON_SVG, "icons/places.png": MENU_ICON_PNG}


@pytest.mark.parametrize("size", [20 * 1024, 1024 * 1024], ids=["20 KiB", "exactly 1 MiB"])
def test_a_file_up_to_one_mib_may_compress_well(size):
    package = _read(_with_file("spa/padding.txt", b" " * size))

    assert "spa/padding.txt" in [file.path for file in package.files]


def test_internal_svg_references_are_allowed():
    svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">'
        b'<defs><linearGradient id="g"/></defs><rect fill="url(#g)"/><use xlink:href="#g"/></svg>'
    )

    assert _read(build_package({**sample_files(), "icon.svg": svg})).icon == svg


@pytest.mark.parametrize(("build", "expected"), [(build, locs) for _, build, locs in REJECTED], ids=[case for case, _, _ in REJECTED])
def test_a_package_breaking_a_rule_is_rejected_at_the_offending_place(build, expected):
    locs = _locs(build())

    # Each expected location is a pattern (plain names match themselves): the package is
    # refused there, whatever else it is also refused for.
    for pattern in expected:
        assert any(re.fullmatch(pattern, loc) for loc in locs), (pattern, locs)


@pytest.mark.parametrize(
    ("setting", "cap", "loc"),
    [
        ("plugins.packages.package_reader.MAX_UNCOMPRESSED_BYTES", 100, "package"),
        ("epicstaff_plugin.package_layout.MAX_FILE_BYTES", len(APP_JS) - 1, "package.spa/assets/app.js"),
        ("epicstaff_plugin.package_layout.MAX_SPA_BYTES", 10, "package.spa"),
    ],
    ids=["uncompressed total", "single file", "spa size"],
)
def test_size_caps_reject_a_package_over_them(monkeypatch, setting, cap, loc):
    monkeypatch.setattr(setting, cap)

    assert loc in _locs(build_package())


@pytest.mark.parametrize(
    ("paths", "loc"),
    [
        (["spa/a", "spa/a/b.js"], "package.spa/a/b.js"),
        (["spa/a/b.js", "spa/a"], "package.spa/a"),
        (["spa/A", "spa/a/b.js"], "package.spa/a/b.js"),
        (["spa/a/b/c.js", "spa/a/b"], "package.spa/a/b"),
    ],
    ids=["file first", "folder first", "differing case", "nested"],
)
def test_a_file_that_is_also_a_folder_of_another_is_rejected(paths, loc):
    assert _locs(build_package({**sample_files(), **{path: b"x" for path in paths}})) == [loc]


@pytest.mark.parametrize(
    "path",
    [
        "../evil.js",
        "spa/../../evil.js",
        "/etc/passwd",
        "spa\\evil.js",
        "C:/evil.js",
        "spa/./index2.html",
        "spa//index2.html",
        "spa/bad\x01name.js",
        unicodedata.normalize("NFD", "spa/caf\u00e9.js"),
    ],
    ids=["dot-dot", "nested dot-dot", "absolute", "backslash", "drive letter", "dot segment", "empty segment", "control character", "not NFC"],
)
def test_unsafe_paths_are_rejected(path):
    assert _locs(build_package(unlisted={path: b"x"})) == ["package"]


@pytest.mark.parametrize(
    "svg",
    [
        b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><foreignObject><div/></foreignObject></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>',
        b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">'
        b'<image xlink:href="https://example.com/x.png"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><rect style="fill: url(https://example.com/x)"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><style>@import url(https://example.com/x.css);</style></svg>',
        b'<!DOCTYPE svg [<!ENTITY x "y">]><svg xmlns="http://www.w3.org/2000/svg">&x;</svg>',
        b"<html><body/></html>",
        b"<svg",
    ],
    ids=["script", "foreignObject", "event handler", "external href", "css url", "css import", "doctype", "not svg", "broken xml"],
)
def test_an_unsafe_svg_icon_is_rejected(svg):
    assert _locs(build_package({**sample_files(), "icon.svg": svg})) == ["package.icon.svg"]
