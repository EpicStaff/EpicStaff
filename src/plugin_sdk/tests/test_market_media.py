"""The rules a market image's bytes follow, the same for `market listing`, `market check` and
EpicStaff's sync: exactly the size and SHA-256 the index lists, the format its extension names
by the file's first bytes, and an inert SVG icon."""

import hashlib

import pytest

from plugin_fixtures import ICON_SVG
from epicstaff_plugin.contracts.market import MediaReference
from epicstaff_plugin.market_media import media_problem, media_type_of

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 24
WEBP = b"RIFF\x1c\x00\x00\x00WEBPVP8 " + b"\x00" * 16
HTML = b"<!doctype html><script>alert(1)</script>"


def _reference(path, data):
    return MediaReference(path=f"packages/weather/media/{path}", sha256=hashlib.sha256(data).hexdigest(), size=len(data))


@pytest.mark.parametrize(
    ("kind", "path", "data"),
    [
        ("screenshot", "shot.png", PNG),
        ("screenshot", "shot.jpg", JPEG),
        ("screenshot", "shot.jpeg", JPEG),
        ("screenshot", "shot.webp", WEBP),
        ("icon", "icon.png", PNG),
        ("icon", "icon.svg", ICON_SVG),
    ],
)
def test_an_image_in_the_format_its_extension_names_passes(kind, path, data):
    assert media_problem(kind, _reference(path, data), data) is None


@pytest.mark.parametrize(
    ("kind", "path", "data", "problem"),
    [
        ("screenshot", "shot.png", HTML, "is not a PNG image"),
        ("screenshot", "shot.jpg", PNG, "is not a JPEG image"),
        ("screenshot", "shot.webp", b"RIFF\x1c\x00\x00\x00AVI LIST" + b"\x00" * 16, "is not a WebP image"),
        ("icon", "icon.png", HTML, "is not a PNG image"),
        ("screenshot", "shot.svg", ICON_SVG, "is not an allowed screenshot format (.png, .jpg, .jpeg, .webp)"),
        ("icon", "icon.jpg", JPEG, "is not an allowed icon format (.png, .svg)"),
    ],
    ids=["html named .png", "png named .jpg", "riff that is not webp", "html icon", "svg screenshot", "jpeg icon"],
)
def test_an_image_whose_bytes_or_extension_do_not_fit_its_kind_is_refused(kind, path, data, problem):
    assert media_problem(kind, _reference(path, data), data) == problem


@pytest.mark.parametrize(
    ("svg", "problem"),
    [
        (b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', "contains a <script> element"),
        (b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>', "onload"),
        (
            b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">'
            b'<image xlink:href="https://tracker.example/pixel.png"/></svg>',
            "references an outside resource",
        ),
    ],
    ids=["script", "event handler", "outside reference"],
)
def test_an_svg_icon_that_is_not_inert_is_refused(svg, problem):
    found = media_problem("icon", _reference("icon.svg", svg), svg)

    assert found is not None and problem in found


SVG_WITH_XHTML = b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:h="http://www.w3.org/1999/xhtml"><rect/>'


# A market icon opened as a document (its own URL in a tab) must not run script or reach out.
@pytest.mark.parametrize(
    ("svg", "problem"),
    [
        (
            SVG_WITH_XHTML + b'<h:iframe srcdoc="&lt;script&gt;parent.document.title=1&lt;/script&gt;"/></svg>',
            "contains an element outside the SVG namespace (<iframe>)",
        ),
        (SVG_WITH_XHTML + b'<h:img srcset="https://example.com/a.png"/></svg>', "contains an element outside the SVG namespace (<img>)"),
        (
            SVG_WITH_XHTML + b'<h:meta http-equiv="refresh" content="0;url=https://example.com/"/></svg>',
            "contains an element outside the SVG namespace (<meta>)",
        ),
        (b'<svg xmlns="http://www.w3.org/2000/svg"><iframe/></svg>', "contains an unknown SVG element (<iframe>)"),
        (b'<svg xmlns="http://www.w3.org/2000/svg"><rect srcdoc="x"/></svg>', "has a srcdoc attribute"),
        (b'<svg xmlns="http://www.w3.org/2000/svg"><g xml:base="https://example.com/"/></svg>', "has an xml:base attribute"),
        (
            b'<svg xmlns="http://www.w3.org/2000/svg"><style>rect{fill:-webkit-image-set("https://example.com/a.png")}</style></svg>',
            "has a style that references an outside resource",
        ),
    ],
    ids=["XHTML iframe srcdoc", "XHTML img srcset", "XHTML meta refresh", "unknown SVG element", "srcdoc", "xml:base", "image-set"],
)
def test_an_svg_icon_with_html_or_a_loading_attribute_or_function_is_refused(svg, problem):
    assert media_problem("icon", _reference("icon.svg", svg), svg) == problem


@pytest.mark.parametrize(
    ("reference_changes", "problem"),
    [
        ({"size": len(PNG) + 1}, f"is {len(PNG)} bytes, but the index lists {len(PNG) + 1}"),
        ({"size": len(PNG) - 1}, f"is {len(PNG)} bytes, but the index lists {len(PNG) - 1}"),
        ({"sha256": "0" * 64}, "does not match the sha256 the index lists"),
    ],
    ids=["one byte short", "one byte over", "other bytes"],
)
def test_bytes_other_than_the_index_lists_are_refused(reference_changes, problem):
    reference = _reference("shot.png", PNG).model_copy(update=reference_changes)

    assert media_problem("screenshot", reference, PNG) == problem


def test_the_size_is_checked_before_the_format():
    # A download cut short is reported as such, not as a broken image.
    reference = _reference("shot.png", PNG)

    assert media_problem("screenshot", reference, PNG[:4]) == f"is 4 bytes, but the index lists {len(PNG)}"


@pytest.mark.parametrize(
    ("kind", "path", "cap"),
    [("icon", "icon.png", 64 * 1024), ("screenshot", "shot.png", 1024 * 1024)],
)
def test_an_image_is_refused_over_its_kind_s_cap_even_when_the_reference_says_so(kind, path, cap):
    # A reference built without the index's validation still cannot carry a larger image.
    data = PNG + b"\x00" * (cap + 1 - len(PNG))
    reference = MediaReference.model_construct(
        path=f"packages/weather/media/{path}", sha256=hashlib.sha256(data).hexdigest(), size=len(data)
    )

    assert media_problem(kind, reference, data) == f"is larger than {cap} bytes, the cap on a {kind}"


@pytest.mark.parametrize(
    ("path", "media_type"),
    [
        ("packages/weather/media/a.png", "image/png"),
        ("packages/weather/media/a.svg", "image/svg+xml"),
        ("packages/weather/media/a.jpg", "image/jpeg"),
        ("packages/weather/media/a.jpeg", "image/jpeg"),
        ("packages/weather/media/a.webp", "image/webp"),
    ],
)
def test_the_media_type_comes_from_the_extension(path, media_type):
    assert media_type_of(path) == media_type


@pytest.mark.parametrize("path", ["packages/weather/media/a.gif", "packages/weather/media/a.PNG", "packages/weather/media/png"])
def test_a_path_no_kind_allows_has_no_media_type(path):
    with pytest.raises(ValueError):
        media_type_of(path)
