"""Fit an audit document into the term length an OpenSearch index accepts,
instead of letting OpenSearch reject the whole document.

OpenSearch indexes every string leaf of a `flat_object` field as a keyword term
`<field>.<dotted.path>=<value>` (and the value alone as `<field>._value`), and
Lucene refuses any term longer than 32766 UTF-8 bytes. One long value, such as
an agent's `llm_request`, would otherwise cost the document all its other data.
"""

from typing import Any

_TERM_LIMIT_BYTES = 32766
# A shortened value stops this far below the limit, so the cut never depends
# on an exact byte count of how OpenSearch joins path and value.
_SAFETY_MARGIN_BYTES = 64
# A key path longer than this is shortened too, so every value under it still
# has room for its own text and a truncation marker within the term limit.
_MAX_PATH_BYTES = _TERM_LIMIT_BYTES - 1024
# A key that must be shortened is cut well below what the path could still
# take, leaving room for the keys nested under it.
_SHORTENED_KEY_BYTES = 256
# The least room a key must have below `_MAX_PATH_BYTES` to still fit a
# shortened key, which is at least its truncation marker (about 40 bytes).
_MIN_KEY_ROOM_BYTES = 64
_NESTED_TOO_DEEP_MARKER = "…[truncated, nested keys too long]"


def fit_document_to_index(
    source: dict[str, Any], flat_object_fields: frozenset[str]
) -> tuple[dict[str, Any], list[str]]:
    """Return `source` with its over-long terms shortened, and the paths that were shortened.

    Under each field in `flat_object_fields`, a string value or key whose term
    would exceed the Lucene limit is cut on a character boundary and ends with
    a marker giving its original size in bytes. An object nested so deep that
    its path leaves no room for another key is replaced by a marker string.
    The text past a cut is not kept anywhere. Other fields are left as they are.

    `source` must already be encodable as UTF-8 (no lone surrogates). Returns
    `source` itself when nothing had to change.
    """
    fitted = source
    shortened_paths: list[str] = []
    for field in sorted(flat_object_fields):
        value = source.get(field)
        if value is None:
            continue
        limited = _limit_value(value, field, shortened_paths)
        if limited is not value:
            if fitted is source:
                fitted = dict(source)
            fitted[field] = limited
    return fitted, shortened_paths


def _limit_value(value: Any, path: str, shortened_paths: list[str]) -> Any:
    if isinstance(value, str):
        return _limit_string(value, path, shortened_paths)
    if isinstance(value, dict):
        return _limit_dict(value, path, shortened_paths)
    if isinstance(value, list):
        # A list has no index in the term: each element is its own term under
        # the list's path.
        items = [_limit_value(item, path, shortened_paths) for item in value]
        if all(limited is item for limited, item in zip(items, value, strict=True)):
            return value
        return items
    return value


def _limit_string(value: str, path: str, shortened_paths: list[str]) -> str:
    prefix_bytes = _utf8_length(f"{path}=")
    if prefix_bytes + _utf8_length(value) <= _TERM_LIMIT_BYTES:
        return value
    shortened_paths.append(path)
    return _shorten(value, _TERM_LIMIT_BYTES - _SAFETY_MARGIN_BYTES - prefix_bytes)


def _limit_dict(mapping: dict, path: str, shortened_paths: list[str]) -> dict | str:
    if mapping and _utf8_length(f"{path}.") + _MIN_KEY_ROOM_BYTES > _MAX_PATH_BYTES:
        # No key, however shortened, fits under this path any more: keep a
        # marker in the object's place so every path stays within the cap.
        shortened_paths.append(path)
        return _NESTED_TOO_DEEP_MARKER
    limited: dict = {}
    changed = False
    for key, item in mapping.items():
        limited_key = _limit_key(key, path, mapping, limited, shortened_paths)
        limited_item = _limit_value(item, f"{path}.{limited_key}", shortened_paths)
        changed = changed or limited_key is not key or limited_item is not item
        limited[limited_key] = limited_item
    return limited if changed else mapping


def _limit_key(
    key: str, parent_path: str, original: dict, limited: dict, shortened_paths: list[str]
) -> str:
    parent_prefix_bytes = _utf8_length(f"{parent_path}.")
    if parent_prefix_bytes + _utf8_length(key) <= _MAX_PATH_BYTES:
        return key
    shortened_paths.append(f"{parent_path}.<key>")
    max_bytes = min(_SHORTENED_KEY_BYTES, _MAX_PATH_BYTES - parent_prefix_bytes)
    candidate = _shorten(key, max_bytes)
    duplicate_number = 2
    # Two long keys with the same start would shorten to the same key, and the
    # second would silently overwrite the first.
    while candidate in original or candidate in limited:
        candidate = _shorten(key, max_bytes, duplicate_number=duplicate_number)
        duplicate_number += 1
    return candidate


def _shorten(text: str, max_bytes: int, *, duplicate_number: int | None = None) -> str:
    """Cut `text` on a character boundary and append a marker, within `max_bytes`."""
    encoded = text.encode("utf-8")
    suffix = f", #{duplicate_number}" if duplicate_number is not None else ""
    marker = f"…[truncated, {len(encoded)} bytes{suffix}]"
    kept_bytes = max(max_bytes - _utf8_length(marker), 0)
    # `ignore` drops only the partial character the byte cut may leave at the end.
    return encoded[:kept_bytes].decode("utf-8", "ignore") + marker


def _utf8_length(text: str) -> int:
    return len(text.encode("utf-8"))
