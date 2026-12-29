from collections.abc import Callable

from import_export.constants import MAIN_ENTITY_KEY
from import_export.preparation import leave_out_skipped_entities
from import_export.registry import entity_registry

_META_KEYS = frozenset({MAIN_ENTITY_KEY, "version"})


def file_id(entry: dict) -> int | None:
    """The entry's id in the file, or None when it is not an integer.

    The review dialog matches entries by integer id only; a hand-made file with
    string or bool ids must not produce an id that never matches.
    """
    entry_id = entry.get("id")
    return entry_id if type(entry_id) is int else None


ReviewProjector = Callable[..., list]
"""Turns a file's entries of one entity type into review items.

`projector(entities, data, *, org_id=None) -> items`. `entities` are the entries the
import creates (`leave_out_skipped_entities`); `data` is the whole file as uploaded, so a
projector can make a decision the import makes on the whole file before it leaves any
entry out; `org_id` is the organization imported into, None for no organization.
`entities` and `data` are untrusted: a projector skips a malformed entry, never raises
on it. A projector that leaves an entry out of the review because the import into
`org_id` will not create it replaces it with None in `entities` rather than removing it,
so that `file_index` keeps counting every entry.
"""

_PROJECTORS: dict[str, ReviewProjector] = {}


def register_review_projector(entity_type: str, projector: ReviewProjector) -> None:
    """Make the import review list what `projector` finds in the file's `entity_type` entries.

    Called from the `ready()` of the app that owns `entity_type`.
    """
    _PROJECTORS[entity_type] = projector


class InspectService:
    def inspect(self, data: dict, org_id: int | None = None) -> dict:
        """List what the importer must review before importing `data` into `org_id`.

        Reviews the file as the import into `org_id` would read it: an unsupported
        entry or one of a type whose feature is switched off is not listed (see
        `leave_out_skipped_entities`), nor is anything a projector finds the import into
        `org_id` drops (such as a carried default config).
        """
        kept_data, _ = leave_out_skipped_entities(data, entity_registry)
        review_items = []
        for key, entities in kept_data.items():
            if key in _META_KEYS or not isinstance(entities, list):
                continue
            projector = _PROJECTORS.get(key)
            if projector is None:
                continue
            review_items.extend(projector(entities, data, org_id=org_id))
        return {"review_items": review_items}
