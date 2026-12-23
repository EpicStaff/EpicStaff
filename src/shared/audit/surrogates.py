from typing import Any

from src.shared.audit.protocols import AuditEventLike


def without_lone_surrogates[M: AuditEventLike](model: M) -> M:
    """Return `model` with every lone surrogate in its field values replaced by U+FFFD.

    Clean a model this way, before `model_dump(mode="json")`, rather than its
    dump: pydantic's JSON mode raises on a lone surrogate in a nested dict key
    and turns one in a top-level dict key into three U+FFFD, while it passes
    one in a value through unchanged. Returns `model` itself when it holds no
    lone surrogate; nested models are not walked.
    """
    cleaned_fields = {}
    for name, value in model:
        cleaned = replace_lone_surrogates(value)
        if cleaned is not value:
            cleaned_fields[name] = cleaned
    if not cleaned_fields:
        return model
    return model.model_copy(update=cleaned_fields)


def replace_lone_surrogates(value: Any) -> Any:
    """Return `value` with every lone UTF-16 surrogate replaced by U+FFFD.

    Python strings can hold a lone surrogate (`json.loads('"\\ud800"')` brings
    one back), but UTF-8 cannot encode it, so one such character makes the
    whole request or bulk body that carries it fail to encode. Walks dicts,
    lists and tuples, cleaning string keys and values; other values pass
    through as is. A changed list or tuple comes back as a plain list or
    tuple (a namedtuple loses its field names, which a JSON dump drops
    anyway). A surrogate pair that arrives as two code points becomes the
    character it encodes.

    Returns `value` itself, not a copy, when it holds no lone surrogate, so a
    caller can tell by identity whether anything changed. Two keys of one dict
    that differ only in their lone surrogates collapse into one, the later
    value winning.
    """
    if isinstance(value, str):
        return _replace_in_text(value)
    if isinstance(value, dict):
        return _replace_in_dict(value)
    if isinstance(value, list | tuple):
        items = [replace_lone_surrogates(item) for item in value]
        if all(cleaned is original for cleaned, original in zip(items, value, strict=True)):
            return value
        # A plain list or tuple, not `type(value)(items)`: a namedtuple's
        # constructor takes one argument per field and would raise here.
        return tuple(items) if isinstance(value, tuple) else items
    return value


def _replace_in_dict(mapping: dict) -> dict:
    cleaned: dict = {}
    changed = False
    for key, item in mapping.items():
        cleaned_key = _replace_in_text(key) if isinstance(key, str) else key
        cleaned_item = replace_lone_surrogates(item)
        changed = changed or cleaned_key is not key or cleaned_item is not item
        cleaned[cleaned_key] = cleaned_item
    return cleaned if changed else mapping


def _replace_in_text(text: str) -> str:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        # A UTF-16 round trip turns each lone surrogate into exactly one U+FFFD
        # and joins a split pair; a UTF-8 one would emit three U+FFFD per surrogate.
        return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
    return text
