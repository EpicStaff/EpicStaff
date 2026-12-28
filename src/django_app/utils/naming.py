"""Names for copies and imports: strip or add a "#N" or "-N" suffix, find renamed copies.

Used wherever a row is created next to existing ones under the same name: import,
copy, recycle-bin restore, storage and webhook paths.
"""

import re

from django.db.models import Case, IntegerField, Q, QuerySet, Value, When


def clean_base_name(base_name: str) -> str:
    """Strips a trailing "#N" (or "# N") suffix from base_name, if present.

    Whitespace around the name is dropped, and so is whitespace before the "#"
    when the suffix is removed; a name that is only a suffix ("#2") is returned
    as is. Split at the last "#" rather than matched with a regex: a lazy base
    group followed by optional whitespace backtracks quadratically over a long
    run of inner spaces, and Python's `re` holds the GIL meanwhile, freezing
    every thread of the web worker.
    """
    name = base_name.strip()
    head, _hash_sign, number = name.rpartition("#")
    base = head.rstrip()
    # A base that spans lines ("A\nB #2") keeps its suffix, as names were always
    # parsed; newlines next to the "#" are still stripped. Without a "#", base is
    # "" and the name is kept.
    if base and "\n" not in base and number.lstrip().isdecimal():
        return base
    return name


def slug_base(name: str) -> str:
    """The name family of a slug: `name` without a trailing "-N" ("orders-2" → "orders").

    A restore locks this family, so "orders" (renamed to "orders-2") and a
    trigger already named "orders-2" can't both claim "orders-2" at once.
    """
    return re.sub(r"-\d+$", "", name.strip())


def ensure_unique_slug(
    base_name: str, existing_names: list[str], max_length: int | None = None
) -> str:
    """`base_name`, or the first free `base_name-N` (N from 2) when it's taken.

    For names that can't hold "#" (webhook paths, secret names), where
    ensure_unique_identifier's " #N" isn't allowed. The base is
    kept whole: "orders-2024" becomes "orders-2024-2", never "orders-2". With
    `max_length`, the base is shortened so the suffix still fits.
    """
    if base_name not in existing_names:
        return base_name
    taken = set(existing_names)
    number = 2
    while True:
        suffix = f"-{number}"
        base = base_name[: max_length - len(suffix)] if max_length else base_name
        if f"{base}{suffix}" not in taken:
            return f"{base}{suffix}"
        number += 1


def ensure_unique_identifier(base_name: str, existing_names: list[str]) -> str:
    """
    Creates new unique name from base_name using a trailing "#N" suffix.

    If base_name is already unique it is returned unchanged. Otherwise any
    existing "#N" (or "# N") suffix is stripped to get the base, and the lowest
    free number (starting at 2) is appended, e.g. "My Node" -> "My Node #2",
    "MyAgent #5" -> "MyAgent #2". A freed base name is never reused once a
    collision has occurred -- the result always carries a number, even if the
    plain base name itself is free.
    """
    if base_name not in existing_names:
        return base_name

    clean_base = clean_base_name(base_name)

    existing_numbers = set()
    pattern = re.compile(rf"^{re.escape(clean_base)}\s*#\s*(\d+)$")

    for name in existing_names:
        if name == clean_base:
            existing_numbers.add(1)
        else:
            match = pattern.match(name)
            if match:
                existing_numbers.add(int(match.group(1)))

    i = 2
    while i in existing_numbers:
        i += 1

    return f"{clean_base} #{i}"


def filter_by_name_or_renamed_copy(queryset: QuerySet, name: str | None) -> QuerySet:
    """Narrow `queryset` to rows named `name` or renamed from it by an earlier import.

    `create_entity` renames on a name collision via `ensure_unique_identifier`
    ("surf" -> "surf #2"), so a reuse lookup by the exact exported name never
    finds that copy again and every re-import mints the next number. Rows with
    the exact name sort first, then renamed copies newest first: the copy an
    earlier import of the same file created stays inside the bounded candidate
    window however many older copies exist. The order is deterministic --
    `ImportService` and `import_entity` each call `find_existing` and must agree.
    """
    if name is None:
        return queryset.none()

    renamed_copy_pattern = rf"^{re.escape(clean_base_name(name))}\s*#\s*\d+$"
    return (
        queryset.filter(Q(name=name) | Q(name__regex=renamed_copy_pattern))
        .annotate(
            is_renamed_copy=Case(
                When(name=name, then=Value(0)), default=Value(1), output_field=IntegerField()
            )
        )
        .order_by("is_renamed_copy", "-id")
    )
