import re
from urllib.parse import quote

_CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f]")


def attachment_disposition(filename: str) -> str:
    """Return the Content-Disposition value that downloads a file under `filename`.

    Follows the rules of the Django gateway, which hands this header on unchanged: an
    ASCII name is a quoted string, any other name is percent-encoded UTF-8, and control
    characters become underscores. `parse_wheel_filename` checks neither the tags of a
    wheel's name nor that its project name is ASCII, so a stored name can hold any of these.
    """
    safe_name = _CONTROL_CHARACTERS.sub("_", filename)
    if not safe_name.isascii():
        return f"attachment; filename*=utf-8''{quote(safe_name)}"
    escaped_name = safe_name.replace("\\", "\\\\").replace('"', '\\"')
    return f'attachment; filename="{escaped_name}"'
