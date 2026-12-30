"""What an import by one caller would do with the secret names an import file gives.

The import review (`InspectService`) is a pure reading of the file. This adds, as a review
section (`register_review_section`, from `TablesConfig.ready()`), what depends on who
imports it and into which organization. Every question is answered by the import's own
rules, read-only: which entries the import leaves out (`imported_data_naming_secrets`),
which custom tools it would reuse by the strategies' `find_reused` (a reused tool keeps its
own bindings, so its code's names bind nothing), and what becomes of each remaining name by
the import's binder (`SecretDeclarationBinder.preview`).
So the review promises what an import run now would do, as long as nothing in the
organization changes in between. One case is stricter in the import: a plugin's service account
may not create a config with a marker for a secret it may not reference, so the whole file is
refused, while the review only gives that name's outcome.
"""

from import_export.constants import MAIN_ENTITY_KEY
from import_export.enums import EntityType
from import_export.hooks import composite_entity_types
from import_export.id_mapper import IDMapper
from import_export.registry import entity_registry
from rbac.access.effective import EffectivePermissions
from rbac.models.enums import Permission, ResourceType
from rest_framework.exceptions import ValidationError

from tables.import_export.secret_names import (
    declared_secret_names,
    export_entries,
    imported_data_naming_secrets,
    marked_secret_names,
)
from tables.services.secrets.declaration_binder import SecretDeclarationBinder


def review_named_secrets(
    data: dict, *, org_id: int | None, user, effective_permissions: EffectivePermissions
) -> dict:
    """Return the import review's secret keys for an import of `data` by `user` into `org_id`.

    `creates_missing_secrets` tells whether a name no live secret holds would get a
    placeholder: only for a caller with USE and CREATE on secrets that is not a plugin's
    service account (without USE the import would be refused). `secret_outcomes` maps
    every name the import would decide to what it would do with it right now (see
    `SecretDeclarationBinder.preview`), `{}` when there is none: the names in every secret
    marker, and those the imported code would be bound to (not a custom tool's the import
    would reuse).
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
        secret_outcomes = binder.preview(sorted(_names_the_import_decides(imported_data, org_id)))
    return {
        "creates_missing_secrets": may_use and binder.creates_missing_secrets,
        "secret_outcomes": secret_outcomes,
    }


def _names_the_import_decides(data: dict, org_id: int | None) -> set[str]:
    """Return the names the file's markers and code give, less the code's of the tools it reuses.

    A marker counts whether its entity would be created or reused, as in the import.
    """
    names = {name for _, marked in marked_secret_names(export_entries(data)) for name in marked}
    reuse = _ToolReusePrediction(data, org_id)
    for entity_type, entry in export_entries(data):
        entry_names = declared_secret_names(entry)
        if not entry_names:
            continue
        if entity_type == EntityType.PYTHON_CODE_TOOL and reuse.is_reused(entry):
            continue
        names.update(entry_names)
    return names


class _ToolReusePrediction:
    """Tell which custom tool entries an import of the file would reuse, writing nothing.

    A tool is matched for reuse on the venv its code runs in, as the import maps it: to
    the existing environment the import would reuse for the file's Venv entry. A venv the
    import would create is a new row no existing tool points at, so a tool running in it
    is created too. Each venv is looked up once, and only for a tool that declares names.
    """

    def __init__(self, data: dict, org_id: int | None):
        self._org_id = org_id
        main_entity = data.get(MAIN_ENTITY_KEY)
        # As the import decides it: in a tools export every tool type is a main type.
        self._main_types = composite_entity_types(main_entity) or (main_entity,)
        self._venv_entries = {entry.get("id"): entry for entry in data.get(EntityType.VENV, [])}
        self._venv_reused: dict[int, bool] = {}
        # Holds the venvs the import would reuse, as the import's own IDMapper would.
        self._id_mapper = IDMapper()

    def is_reused(self, tool_entry: dict) -> bool:
        python_code = tool_entry.get("python_code") or {}
        venv_id = python_code.get("venv")
        if venv_id and not self._is_venv_reused(venv_id):
            return False
        try:
            existing = entity_registry.get_strategy(EntityType.PYTHON_CODE_TOOL).find_reused(
                tool_entry,
                self._id_mapper,
                is_main=EntityType.PYTHON_CODE_TOOL in self._main_types,
                org_id=self._org_id,
            )
        except ValidationError:
            # A value the import's serializers refuse: the import refuses the whole file
            # before it binds anything, so the entry is simply not taken for reused.
            return False
        return existing is not None

    def _is_venv_reused(self, venv_id) -> bool:
        # Anything but an id the file declares under Venv fails the import itself.
        if not isinstance(venv_id, int) or venv_id not in self._venv_entries:
            return False
        if venv_id not in self._venv_reused:
            existing = entity_registry.get_strategy(EntityType.VENV).find_reused(
                self._venv_entries[venv_id],
                self._id_mapper,
                is_main=EntityType.VENV in self._main_types,
                org_id=self._org_id,
            )
            if existing is not None:
                self._id_mapper.map(EntityType.VENV, venv_id, existing.pk, was_created=False)
            self._venv_reused[venv_id] = existing is not None
        return self._venv_reused[venv_id]
