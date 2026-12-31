"""What an import by one caller would do with the secret names an import file gives.

The import review (`InspectService`) is a pure reading of the file. This adds, as a review
section (`register_review_section`, from `TablesConfig.ready()`), what depends on who
imports it and into which organization. Every question is answered by the import's own
rules, read-only: which entries the import leaves out (`imported_data_naming_secrets`),
which entries it would reuse by the strategies' `find_reused` (a reused entity keeps the
secrets it has, so the names of its code and links decide nothing), which linked secrets an
entry takes at all (`LinkedSecretsStrategy.used_secret_names`), and what becomes of each
remaining name by the import's binder (`SecretDeclarationBinder.preview`).
So the review promises what an import run now would do, as long as nothing in the
organization changes in between. One case is stricter in the import: a config or a
tool connection it creates may not hold a marker for a secret the importer may not use (a
hidden one and, for a custom role, an absent one included), so the whole file is refused,
while the review only gives that name's outcome. And the outcome is the name's: a
live secret reads `bound` even if a webhook trigger of the file then finds that its value
cannot authenticate it, which the import reports for that trigger (`unsuitable_value`).
"""

from collections.abc import Hashable

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DataError
from import_export.constants import MAIN_ENTITY_KEY
from import_export.enums import EntityType
from import_export.hooks import composite_entity_types
from import_export.id_mapper import IDMapper
from import_export.registry import entity_registry
from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models.enums import Permission, ResourceType
from rest_framework.exceptions import ValidationError

from tables.import_export.secret_names import (
    export_entries,
    importable_secret_names,
    imported_data_naming_secrets,
    marked_secret_names,
    names_given_to_created,
)
from tables.services.secrets.declaration_binder import SecretDeclarationBinder


def review_named_secrets(
    data: dict, *, org_id: int | None, user, effective_permissions: EffectivePermissions
) -> dict:
    """Return the import review's secret keys for an import of `data` by `user` into `org_id`.

    `secret_names` are the names the file gives (`importable_secret_names`). They come from the
    file alone, so every caller gets them; the review lists them when there are no outcomes.
    `creates_missing_secrets` tells whether a name no live secret holds would get a
    placeholder: only for a caller with Create, View and Use on new secrets that is not a plugin's
    service account (without USE the import would be refused). `secret_outcomes` maps
    every name the import would decide to what it would do with it right now (see
    `SecretDeclarationBinder.preview`), `{}` when there is none: the names in every secret
    marker, and those that the code and the links of the entries it would create give.
    It is None when the caller lacks READ or USE on secrets: without READ it may not
    learn which secrets exist, and without USE the import would be refused. Nothing is
    written, names resolve only in `org_id`, and without those rights nothing is queried.

    Args:
        data: The shape-checked file at the current version. The names of the entries the
            import leaves out do not count.
    """
    binder = SecretDeclarationBinder.for_import(
        org_id=org_id, user=user, effective_permissions=effective_permissions
    )
    may_use = effective_permissions.can(ResourceType.SECRETS, Permission.USE)
    may_read = effective_permissions.can(ResourceType.SECRETS, Permission.READ)
    secret_outcomes = None
    if may_use and may_read:
        imported_data = imported_data_naming_secrets(data, organization_id=org_id)
        secret_outcomes = binder.preview(
            sorted(_names_the_import_decides(imported_data, org_id, effective_permissions))
        )
    return {
        "secret_names": importable_secret_names(data),
        "creates_missing_secrets": may_use and binder.creates_missing_secrets,
        "secret_outcomes": secret_outcomes,
    }


def _names_the_import_decides(
    data: dict, org_id: int | None, effective_permissions: EffectivePermissions
) -> set[str]:
    """Return the names the file's markers, code and links give, less those only reused entries give.

    A marker counts whether its entity would be created or reused, as in the import.
    """
    names = {name for _, marked in marked_secret_names(export_entries(data)) for name in marked}
    reuse = _ReusePrediction(data, org_id, effective_permissions)
    for entity_type, entry in export_entries(data):
        entry_names = names_given_to_created(entity_type, entry)
        if entry_names and not reuse.is_reused(entity_type, entry):
            names.update(entry_names)
    return names


# The entry a config is matched for reuse on, beside its own fields. A decision config is
# matched on its LLM config too, but one that takes a secret links none.
_MODEL_TYPE_BY_CONFIG_TYPE = {
    EntityType.LLM_CONFIG: EntityType.LLM_MODEL,
    EntityType.EMBEDDING_CONFIG: EntityType.EMBEDDING_MODEL,
}


class _ReusePrediction:
    """Tell which entries an import of the file would reuse, writing nothing.

    Asks the strategies' own `find_reused`. Some match an entry on where another one of the
    file lands, so that one is looked up first and mapped, once each:

    - a custom tool on the venv its code runs in. A venv the import would create is a new row
      no existing tool points at, so a tool running in it is created too;
    - an LLM or embedding config on the provider and name of its model. For a model the
      import would create, any existing row of that provider and name answers the same; with
      none, no config of it exists either, so the config is created too.
    """

    def __init__(self, data: dict, org_id: int | None, effective_permissions: EffectivePermissions):
        self._data = data
        self._org_id = org_id
        main_entity = data.get(MAIN_ENTITY_KEY)
        # As the import decides it: in a tools export every tool type is a main type.
        self._main_types = composite_entity_types(main_entity) or (main_entity,)
        # Holds the rows the entries depended on would land on, as the import's own would.
        # Only items the importer may view are reused, so the review tells of no other.
        self._id_mapper = IDMapper._for_importer(
            EntityPermissionResolver(effective_permissions, org_id)
        )
        self._mapped: dict[tuple[EntityType, Hashable], bool] = {}

    def is_reused(self, entity_type: str | None, entry: dict) -> bool:
        # A flow's node gives its type itself, so it may be anything.
        if not isinstance(entity_type, str) or not entity_registry.has_strategy(entity_type):
            return False
        try:
            return self._is_dependency_mapped(entity_type, entry) and (
                self._find_reused(entity_type, entry) is not None
            )
        except (ValidationError, DjangoValidationError, DataError, TypeError, ValueError):
            # A value the lookup cannot compare: the import fails on it too, so the entry is
            # simply not taken for reused.
            return False

    def _is_dependency_mapped(self, entity_type: str, entry: dict) -> bool:
        """Map what the entry is matched on; False when that leaves nothing it could match."""
        if entity_type == EntityType.PYTHON_CODE_TOOL:
            venv_id = (entry.get("python_code") or {}).get("venv")
            return not venv_id or self._is_mapped(EntityType.VENV, venv_id)
        if entity_type in _MODEL_TYPE_BY_CONFIG_TYPE:
            return self._is_mapped(_MODEL_TYPE_BY_CONFIG_TYPE[entity_type], entry.get("model"))
        return True

    def _is_mapped(self, entity_type: EntityType, file_id) -> bool:
        # Anything but an id the file declares fails the import itself.
        if not isinstance(file_id, Hashable):
            return False
        key = (entity_type, file_id)
        if key not in self._mapped:
            existing = self._existing_dependency(entity_type, file_id)
            if existing is not None:
                self._id_mapper.map(entity_type, file_id, existing.pk, was_created=False)
            self._mapped[key] = existing is not None
        return self._mapped[key]

    def _existing_dependency(self, entity_type: EntityType, file_id: Hashable):
        # The first entry of an id wins, as in the import.
        entries = self._data.get(entity_type, [])
        entry = next((entry for entry in entries if entry.get("id") == file_id), None)
        if entry is None:
            return None
        existing = self._find_reused(entity_type, entry)
        if existing is None and entity_type in _MODEL_TYPE_BY_CONFIG_TYPE.values():
            existing = entity_registry.get_strategy(entity_type).find_same_named(entry)
        return existing

    def _find_reused(self, entity_type: str, entry: dict):
        return entity_registry.get_strategy(entity_type).find_reused(
            entry,
            self._id_mapper,
            is_main=entity_type in self._main_types,
            org_id=self._org_id,
        )
