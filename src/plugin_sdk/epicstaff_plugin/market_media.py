"""The images of a market listing: the rules their bytes must follow, one implementation for the
market tools (`epicstaff-plugin market listing` and `market check`) and for EpicStaff's sync.

An index names each image with a `MediaReference` (path, `sha256`, `size`), and the index models
already hold its path and size to the rules of its kind (`MEDIA_KINDS`). `media_problem` checks
the downloaded bytes: exactly `size` bytes, then the SHA-256, then the format by the file's first
bytes, and for an SVG icon that it is inert (`package_layout.icon_problem`, the rule a package
icon follows). Images are never decoded here: the browser decodes them in `<img>`.
"""

import hashlib

from epicstaff_plugin.contracts.market import MEDIA_KINDS, MediaKind, MediaReference
from epicstaff_plugin.package_layout import icon_problem

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_JPEG_SIGNATURE = b"\xff\xd8\xff"
_RIFF = b"RIFF"
_WEBP = b"WEBP"
_FORMAT_NAMES = {
    "image/png": "PNG",
    "image/jpeg": "JPEG",
    "image/webp": "WebP",
    "image/svg+xml": "SVG",
}


def media_type_of(path: str) -> str:
    """Return the media type of an image path by its extension, as EpicStaff serves it.

    Raises:
        ValueError: No kind of image has this extension.
    """
    for rules in MEDIA_KINDS.values():
        if (media_type := rules.media_type_of(path)) is not None:
            return media_type
    raise ValueError(f"{path} is not a market image (no kind has its extension)")


def media_problem(kind: MediaKind, reference: MediaReference, data: bytes) -> str | None:
    """Return why `data` may not be used as the `kind` image `reference` names, or None.

    Checked in this order, so a download that was cut short or swapped is reported as such
    before its format is looked at: the extension is one `kind` allows, `data` is exactly
    `reference.size` bytes and within the kind's cap, its SHA-256 is `reference.sha256`, and its
    first bytes are those of the format the extension names. An SVG must also be inert: SVG
    elements only, no script, event handler, outside reference, animation or DOCTYPE. The message reads after the
    image's path ("is not a PNG image").
    """
    rules = MEDIA_KINDS[kind]
    media_type = rules.media_type_of(reference.path)
    if media_type is None:
        return f"is not an allowed {kind} format ({', '.join(rules.extensions)})"
    if len(data) != reference.size:
        return f"is {len(data)} bytes, but the index lists {reference.size}"
    if len(data) > rules.max_bytes:
        return f"is larger than {rules.max_bytes} bytes, the cap on a {kind}"
    if hashlib.sha256(data).hexdigest() != reference.sha256:
        return "does not match the sha256 the index lists"
    if media_type == "image/svg+xml":
        return icon_problem(reference.path, data, rules.max_bytes)
    if not _starts_as(media_type, data):
        return f"is not a {_FORMAT_NAMES[media_type]} image"
    return None


def _starts_as(media_type: str, data: bytes) -> bool:
    match media_type:
        case "image/png":
            return data.startswith(_PNG_SIGNATURE)
        case "image/jpeg":
            return data.startswith(_JPEG_SIGNATURE)
        case "image/webp":
            return data[:4] == _RIFF and data[8:12] == _WEBP
    return False
