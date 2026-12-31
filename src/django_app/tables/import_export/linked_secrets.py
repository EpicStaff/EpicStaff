"""How the secret an entity links to by foreign key travels in an export file: by name.

The secret of a model config's API key, an MCP tool's or webhook trigger's auth and a
Telegram trigger node's bot key is a foreign key to `Secret`. An export writes the secret's
name under `<foreign key>_name`; an import decides that name with the file's other secret
names (`IDMapper.secret_binder`) and links what it gets to the entity it creates.

A new such entity type: base its strategy on `LinkedSecretsStrategy`, set
`linked_secret_fields`, add `exported_secret_names` to its export and save it with
`linked_secrets`. The secrets:USE gate and the import review then read its names by
themselves (`tables.import_export.secret_names`).
"""

from collections.abc import Callable
from typing import Literal

from import_export.id_mapper import IDMapper
from import_export.preparation import shape_error_label
from import_export.strategies.base import EntityImportExportStrategy

from tables.import_export.utils import chosen_secret_binder
from tables.models import Secret
from tables.services.secrets.declaration_binder import SecretBindingOwner


def secret_name_key(field: str) -> str:
    """Return the file's key naming the secret that the foreign key `field` links."""
    return f"{field}_name"


def exported_secret_name(secret: Secret | None) -> str | None:
    """Return the name an export gives `secret`: None for a binned or a system one."""
    # Forward access to a foreign key passes the managers by, so it returns those too.
    if secret is None or not secret.active or secret.system:
        return None
    return secret.name


class LinkedSecretsStrategy(EntityImportExportStrategy):
    """A strategy whose entity links secrets by foreign key (see the module docstring).

    Attributes:
        linked_secret_fields: The foreign keys to `Secret` the file names a secret for.
        owner_name_field: The entry's field holding its name, for `missing_secrets`.
    """

    linked_secret_fields: tuple[str, ...]
    owner_name_field: str = "custom_name"

    def exported_secret_names(self, instance) -> dict[str, str | None]:
        """Return the file's name keys of `instance`: names only, never an id or a value."""
        return {
            secret_name_key(field): exported_secret_name(getattr(instance, field))
            for field in self.linked_secret_fields
        }

    def named_secrets(self, entry: dict) -> dict[str, str]:
        """Return the secret names `entry` holds, by foreign key.

        The file is untrusted: a value that is no text names nothing (`shape_errors`
        refuses it).
        """
        names = {field: entry.get(secret_name_key(field)) for field in self.linked_secret_fields}
        return {field: name for field, name in names.items() if isinstance(name, str)}

    def used_secret_names(self, entry: dict) -> dict[str, str]:
        """Return the names of `named_secrets` an import that creates `entry` decides.

        All of them, unless what the entry becomes takes no secret.
        """
        return self.named_secrets(entry)

    def linked_secrets(
        self,
        entry: dict,
        id_mapper: IDMapper,
        *,
        is_suitable: Callable[[Secret], bool] | None = None,
    ) -> dict[str, Secret | None]:
        """Decide the names `entry` uses and return the secret to link, by foreign key.

        Call it once for every entry the import creates, with the name the entry has in the
        file, before an import renames it. A name left without a secret links None and is
        reported in `missing_secrets`.

        Args:
            is_suitable: See `SecretDeclarationBinder.link`.

        Raises:
            RuntimeError: `entry` names a secret and nobody chose a binder for the import.
        """
        used_names = self.used_secret_names(entry)
        secrets: dict[str, Secret | None] = dict.fromkeys(self.linked_secret_fields)
        for field, name in used_names.items():
            owner_name = entry.get(self.owner_name_field)
            secrets[field] = chosen_secret_binder(id_mapper).link(
                name,
                owner=SecretBindingOwner(
                    entity_type=self.entity_type.value,
                    name=None if owner_name is None else str(owner_name),
                    field=field,
                ),
                is_suitable=is_suitable,
            )
        # A placeholder may be created just now, after the importer's secrets were read.
        if any(secret is not None and secret.is_placeholder for secret in secrets.values()):
            id_mapper._forget_secret_actors()
        return secrets

    def shape_errors(
        self,
        export_data: dict,
        *,
        stage: Literal["before_conversion", "after_conversion"],
    ) -> list[str]:
        """After conversion: every key naming a linked secret holds text or null."""
        errors = super().shape_errors(export_data, stage=stage)
        if stage != "after_conversion":
            return errors
        for entry in self.file_entries(export_data):
            for field in self.linked_secret_fields:
                name = entry.get(secret_name_key(field))
                if name is not None and not isinstance(name, str):
                    label = shape_error_label(self.entity_type, entry)
                    errors.append(f"{label}: {secret_name_key(field)} must be a string or null.")
        return errors

    def file_entries(self, export_data: dict) -> list[dict]:
        """Return the file's entries of this type; a flow node's are also inside the flows."""
        return export_data.get(self.entity_type, [])
