"""Names for copies and imports: strip or add a "#N" or "-N" suffix, find renamed copies.

Used wherever a row is created next to existing ones under the same name: import,
copy, recycle-bin restore, storage and webhook paths.
"""

import re

from django.db.models import Case, IntegerField, Q, QuerySet, Value, When

# The room a name family cut to its column keeps for a " #N" suffix: N up to 9999.
_WIDEST_NUMBER_SUFFIX = " #9999"


def truncate_for_suffix(base: str, suffix: str, max_length: int | None) -> str:
    """Return `base`, cut short enough that `base + suffix` fits in `max_length` characters.

    Returned whole when it already fits or `max_length` is None (an unlimited column).
    """
    if max_length is None or len(base) + len(suffix) <= max_length:
        return base
    return base[: max(max_length - len(suffix), 0)]


def fitted_name_family(name: str, max_length: int | None) -> str:
    """Return the name family ensure_unique_identifier numbers `name` in, within `max_length`.

    That is clean_base_name(name), cut when it leaves no room for a " #N" suffix
    (N up to 9999). The cut string is a family of its own: copy-name locks, the
    names counted as taken and the numbered result all come from it, so every
    over-long name sharing that prefix lands in the one family.
    """
    family = clean_base_name(name)
    fitted = truncate_for_suffix(family, _WIDEST_NUMBER_SUFFIX, max_length)
    # rstrip: a cut must not end in a space, whether it is used bare or before " #N".
    return fitted if fitted == family else fitted.rstrip()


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
        base = truncate_for_suffix(base_name, suffix, max_length)
        if f"{base}{suffix}" not in taken:
            return f"{base}{suffix}"
        number += 1


def ensure_unique_identifier(
    base_name: str, existing_names: list[str], max_length: int | None = None
) -> str:
    """
    Creates new unique name from base_name using a trailing "#N" suffix.

    If base_name is already unique it is returned unchanged. Otherwise any
    existing "#N" (or "# N") suffix is stripped to get the base, and the lowest
    free number (starting at 2) is appended, e.g. "My Node" -> "My Node #2",
    "MyAgent #5" -> "MyAgent #2". A freed base name is never reused once a
    collision has occurred -- the result always carries a number, even if the
    plain base name itself is free.

    With `max_length`, a base too long to take the suffix is cut first
    (fitted_name_family), so the result fits the column for N up to 9999;
    `existing_names` must then hold every taken name starting with the cut base.
    """
    if base_name not in existing_names:
        return base_name

    clean_base = fitted_name_family(base_name, max_length)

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

    Copies are matched in the family `create_entity` numbers them in: the name cut
    to the model's `name` column (fitted_name_family), so a renamed copy of an
    over-long name is found again.
    """
    if name is None:
        return queryset.none()

    max_length = queryset.model._meta.get_field("name").max_length
    family = fitted_name_family(name, max_length)
    renamed_copy_pattern = rf"^{re.escape(family)}\s*#\s*\d+$"
    return (
        queryset.filter(Q(name=name) | Q(name__regex=renamed_copy_pattern))
        .annotate(
            is_renamed_copy=Case(
                When(name=name, then=Value(0)), default=Value(1), output_field=IntegerField()
            )
        )
        .order_by("is_renamed_copy", "-id")
    )
