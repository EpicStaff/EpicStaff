import re

from django.utils.http import content_disposition_header

_CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f]")


def file_disposition(filename: str, *, as_attachment: bool) -> str:
    """Return the Content-Disposition value that serves a file under `filename`.

    Control characters become underscores: Django's own function keeps them, and a
    newline in a header value fails the whole response. An empty name leaves the
    disposition alone, where Django's function returns None for an inline file.
    """
    safe_name = _CONTROL_CHARACTERS.sub("_", filename)
    return content_disposition_header(as_attachment, safe_name) or "inline"
