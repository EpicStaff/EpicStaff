"""The secret names an import file's Python code declares, read straight from the file.

Each code object (`python_code`, and a classification decision table node's
`pre_python_code` and `post_python_code`) may carry `secret_names`: the names of the
secrets it may read. These helpers answer which names an entry declares, for the
secrets:USE gate the import services run before writing and for the import review.
"""

from collections.abc import Iterable, Iterator

from tables.import_export.constants import SECRET_NAMES_KEY
from tables.import_export.enums import EntityType

PYTHON_CODE_FIELDS = ("python_code", "pre_python_code", "post_python_code")


def declared_secret_names(entry: dict) -> list[str]:
    """Return the sorted names every code object of one file entry declares, joined.

    The file is untrusted: a code object or name list of the wrong shape adds nothing,
    never raises. The import services run this only after the shape check has refused
    such a file, so there it misses nothing.
    """
    names: set[str] = set()
    for field in PYTHON_CODE_FIELDS:
        names.update(code_secret_names(entry.get(field)))
    return sorted(names)


def code_secret_names(python_code) -> list[str]:
    """Return the sorted, distinct names one code object of the file declares.

    Untrusted like the whole file: anything but a code object holding a list of strings
    declares nothing.
    """
    if not isinstance(python_code, dict):
        return []
    secret_names = python_code.get(SECRET_NAMES_KEY)
    if isinstance(secret_names, list) and all(isinstance(name, str) for name in secret_names):
        return sorted(set(secret_names))
    return []


def any_declares_secrets(entries: Iterable[dict]) -> bool:
    """Return whether the code of any of `entries` declares a secret."""
    return any(declared_secret_names(entry) for entry in entries)


def export_entries(export_data: dict) -> Iterator[dict]:
    """Yield every entry of a shape-checked export file, a flow's nodes included."""
    for entity_type in EntityType:
        for entry in export_data.get(entity_type, []):
            yield entry
            if entity_type == EntityType.GRAPH:
                yield from entry.get("nodes", [])
