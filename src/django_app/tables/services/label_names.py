from tables.models.label_models import Label

_NAME_MAX_LENGTH = Label._meta.get_field("name").max_length


def indexed_label_name(name: str, taken_names: set[str]) -> str:
    """Return `name` with the lowest free " #<n>" suffix, n from 1.

    `taken_names` holds lowercase names, so letter case is ignored. A name too long for
    the suffix is cut before it.
    """
    index = 1
    while True:
        suffix = f" #{index}"
        candidate = name[: _NAME_MAX_LENGTH - len(suffix)] + suffix
        if candidate.lower() not in taken_names:
            return candidate
        index += 1
