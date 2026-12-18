"""
Builds an informational manifest of the storage files/folders an agent may
access, rendered as a single ``ContextAttachment`` injected before the first
LLM call.

Each path line states both what is allowed ("may: ...") and what is denied
("may not: ...") for that path explicitly, so the model never has to infer
a denial from an unrelated example — leaving denials implicit previously
caused the model to over-generalise a single denial example to unrelated
paths and operations.

Each line states what the run's storage credentials enforce on that path, the
way the storage policy applies the file access entries: a folder's flags reach
everything inside it, a deny wins over any allow, viewing a folder also lists
it, and a file has no "list" of its own (it is listed through its folder).
Permission verbs mean different things for a folder than for a file, so the
legend renders a separate section per kind, each listing only the verbs
actually allowed somewhere on specs of that kind.

Pure function, no I/O, no S3 network calls — ``S3FileSpec.metadata`` is
whatever ``base_node_payload_service._build_s3_pool`` attached on the Django
side and must be read defensively since it crosses a service boundary.
"""

from __future__ import annotations

import unicodedata

from shared.models.agent_service import ContextAttachment, S3FileSpec

_FOLDER_OPERATIONS = ("list", "view", "edit", "delete")

# A file's "list" flag grants nothing: a file is listed through its folder.
_FILE_OPERATIONS = ("view", "edit", "delete")

# The flags that decide an operation. The storage policy lists a folder for its
# "view" flag too, and refuses to list it when either flag is denied.
_DECIDING_FLAGS = {
    "list": ("can_list", "can_view"),
    "view": ("can_view",),
    "edit": ("can_edit",),
    "delete": ("can_delete",),
}

_CHARACTER_ESCAPES = {"\\": "\\\\", "\n": "\\n", "\r": "\\r", "\t": "\\t"}

_LINE_BREAKING_CATEGORIES = frozenset({"Cc", "Zl", "Zp"})


def _is_line_breaking_character(character: str) -> bool:
    """True for a character a line-based reader treats as ending a line.

    Covers Cc (C0/C1 controls, e.g. NEL U+0085), Zl (U+2028) and Zp (U+2029) —
    a superset of what str.splitlines() treats as a line boundary.
    """
    return unicodedata.category(character) in _LINE_BREAKING_CATEGORIES


_FILE_OPERATION_DESCRIPTIONS = {
    "view": "view: read the contents",
    "edit": "edit: modify or overwrite the contents",
    "delete": "delete: remove it permanently",
}

_FOLDER_OPERATION_DESCRIPTIONS = {
    "list": "list: enumerate the entries inside this folder",
    "view": "view: read the contents of entries inside it",
    "edit": "edit: create or overwrite entries inside it",
    "delete": "delete: delete entries inside it",
}


def build_s3_manifest(specs: list[S3FileSpec]) -> ContextAttachment | None:
    """Render ``specs`` into one system ``ContextAttachment``, or ``None`` if empty."""
    if not specs:
        return None

    lines = [_render_line(spec, specs) for spec in specs]
    legend_lines = _render_legend(specs)
    content = "\n".join(
        [
            "Files and folders you have access to:",
            *lines,
            "",
            *legend_lines,
            "You have no access to any other path in storage.",
        ]
    )

    return ContextAttachment(role="system", source="s3", content=content)


def _render_legend(specs: list[S3FileSpec]) -> list[str]:
    folder_operations, file_operations = _operations_present_by_kind(specs)

    if not folder_operations and not file_operations:
        return []

    lines = [
        (
            "What each permission means (each is granted independently — having "
            "one does NOT imply any other):"
        )
    ]

    if folder_operations:
        lines.append("Folders:")
        lines.extend(_render_legend_bullets(folder_operations, _FOLDER_OPERATION_DESCRIPTIONS))

    if file_operations:
        if folder_operations:
            lines.append("")

        lines.append("Files:")
        lines.extend(_render_legend_bullets(file_operations, _FILE_OPERATION_DESCRIPTIONS))

    lines.append("")
    lines.append(
        "Each path above lists exactly what you may and may not do with "
        "it; what a folder allows also applies to everything inside it that "
        "is not listed. Treat that per-path list as authoritative — do not "
        "generalise a restriction on one path to another path, or from "
        "one operation to another. If an operation is listed as allowed "
        "for a path, perform it with your tools when asked; do not "
        "refuse it or ask for confirmation first."
    )
    lines.append("")

    return lines


def _render_legend_bullets(operations_present: set[str], descriptions: dict[str, str]) -> list[str]:
    return [
        f"- {descriptions[operation]}"
        for operation in _FOLDER_OPERATIONS
        if operation in operations_present
    ]


def _operations_present_by_kind(specs: list[S3FileSpec]) -> tuple[set[str], set[str]]:
    folder_operations: set[str] = set()
    file_operations: set[str] = set()

    for spec in specs:
        allowed_operations = set(_effective_operations(spec, specs)[0])

        if not allowed_operations:
            continue

        if _is_folder(spec):
            folder_operations |= allowed_operations
        else:
            file_operations |= allowed_operations

    return folder_operations, file_operations


def _is_folder(spec: S3FileSpec) -> bool:
    metadata = spec.metadata or {}
    item_type = metadata.get("item_type")

    if item_type == "folder":
        return True

    if item_type == "file":
        return False

    return spec.path.endswith("/")


def _covers(container: S3FileSpec, spec: S3FileSpec) -> bool:
    """Whether ``container`` is ``spec``'s path, or a folder ``spec`` lies in."""
    if container.path == spec.path:
        return True

    return _is_folder(container) and spec.path.startswith(container.path.rstrip("/") + "/")


def _render_line(spec: S3FileSpec, specs: list[S3FileSpec]) -> str:
    metadata = spec.metadata or {}
    descriptor = _render_descriptor(metadata)
    allowed_operations, denied_operations = _effective_operations(spec, specs)

    line = f"- {_escape_path(spec.path)}"

    if descriptor:
        line += f" ({descriptor})"

    if allowed_operations:
        line += f" — may: {', '.join(allowed_operations)}"

    if denied_operations:
        line += f" — may not: {', '.join(denied_operations)}"

    return line


def _escape_path(path: str) -> str:
    """Escape control characters so a path cannot forge manifest lines.

    Escaping, not stripping, keeps distinct paths distinct — the backslash is
    escaped too so a literal "\\n" and a real newline can't collide. A legacy
    name holding a control character becomes unaddressable by the agent (not
    by the user), which is preferred over letting it forge a manifest line.
    """
    return "".join(_escape_character(character) for character in path)


def _escape_character(character: str) -> str:
    escape = _CHARACTER_ESCAPES.get(character)

    if escape is not None:
        return escape

    if not _is_line_breaking_character(character):
        return character

    code_point = ord(character)

    if code_point <= 0xFF:
        return f"\\x{code_point:02x}"

    return f"\\u{code_point:04x}"


def _render_descriptor(metadata: dict) -> str:
    item_type = metadata.get("item_type")

    if not item_type:
        return ""

    size = metadata.get("size")

    if item_type == "folder" or size is None:
        return item_type

    return f"{item_type}, {_format_size(size)}"


def _flags(spec: S3FileSpec) -> dict:
    flags = (spec.metadata or {}).get("flags")
    return flags if isinstance(flags, dict) else {}


def _effective_operations(spec: S3FileSpec, specs: list[S3FileSpec]) -> tuple[list[str], list[str]]:
    """The operations allowed and refused on ``spec``'s path, as its credentials enforce them.

    An operation is allowed when the path's own flags or a folder it lies in allow it
    and none of them deny it. A spec whose own flags are unreadable states nothing.
    """
    if not isinstance((spec.metadata or {}).get("flags"), dict):
        return [], []

    covering_flags = [_flags(container) for container in specs if _covers(container, spec)]
    allowed = []
    denied = []

    for operation in _FOLDER_OPERATIONS if _is_folder(spec) else _FILE_OPERATIONS:
        values = {
            flags.get(flag_name)
            for flags in covering_flags
            for flag_name in _DECIDING_FLAGS[operation]
        }

        if "allow" in values and "deny" not in values:
            allowed.append(operation)
        else:
            denied.append(operation)

    return allowed, denied


def _format_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"

    if size_bytes < 1024 * 1024:
        return f"{_round(size_bytes / 1024)} KB"

    return f"{_round(size_bytes / (1024 * 1024))} MB"


def _round(value: float) -> str:
    rounded = round(value, 1)

    if rounded == int(rounded):
        return str(int(rounded))

    return str(rounded)
