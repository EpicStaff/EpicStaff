"""Single implementation of storage-path validation, shared by the different
project packages, so permission checks and key building can
never disagree on what a safe path looks like.

Lives inside `epicstaff_storage/` rather than a sibling `shared` module
because the sandbox installs exactly this directory as the `epicstaff_storage`
package into the ephemeral venv that runs flow code.
Not exported via `__init__.py`'s `__all__` — internal to both
consumers, not part of the customer-facing SDK surface.
"""

import posixpath


def effective_extension(path: str) -> str:
    """Return the lowercase extension a file ends up with once saved, such as ``.exe``.

    Windows drops trailing dots and spaces when it creates a file, so ``tool.exe.``
    becomes ``tool.exe``. Extension blocklists must compare this value, not the raw one.
    """
    return posixpath.splitext(path.rstrip(". "))[1].lower()


def sanitize_storage_path(
    path: str, *, allow_empty: bool, allow_leading_slash: bool = False
) -> str:
    """Normalize a caller-provided path and raise ValueError if it can escape the target folder.

    ``allow_leading_slash`` controls how a leading ``/`` is treated:

    - ``False`` (default) — an absolute-looking path is rejected as an escape
      attempt. Use this for inputs where an absolute path is never legitimate,
      e.g. archive member names (a zip/tar entry named ``/etc/passwd`` is the
      classic zip-slip attack).
    - ``True`` — a leading ``/`` is stripped and the path is treated as
      root-relative, matching the API's documented convention of storage
      paths like ``/reports/`` (see ``StoragePathQuerySerializer.path``
      help text). Traversal segments (``..``) are still rejected after the
      slash is stripped, so this does not weaken escape protection.
    """
    if not path:
        if allow_empty:
            return ""
        raise ValueError("Path must not be empty")

    if "\x00" in path:
        raise ValueError(f"Path contains a null byte: {path!r}")

    normalized_input = path.replace("\\", "/")
    if allow_leading_slash:
        normalized_input = normalized_input.lstrip("/")

    normalized = posixpath.normpath(normalized_input)

    if normalized == "." or normalized.strip("/") == "":
        if allow_empty:
            return ""
        raise ValueError("Path must not be empty")

    if posixpath.isabs(normalized) or normalized == ".." or normalized.startswith("../"):
        raise ValueError(f"Path escapes the target folder: {path!r}")

    return normalized
