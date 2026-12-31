"""How an import turns the secret names of its file into the organization's secrets.

Registered from `TablesConfig.ready()`: `choose_secret_binder` with `register_import_setup`,
so every import has a binder before it writes, and `require_marked_secrets` with
`register_import_opening_step`, so the secrets that markers name exist before the first
strategy runs. The names code declares and those of linked secrets are decided later, by the
strategy that creates the entity (`create_imported_python_code`,
`LinkedSecretsStrategy.linked_secrets`).
"""

from import_export.hooks import ImportSetupContext
from import_export.id_mapper import IDMapper

from tables.import_export.secret_names import export_entries, marked_secret_names
from tables.services.secrets.declaration_binder import SecretDeclarationBinder


def choose_secret_binder(id_mapper: IDMapper, context: ImportSetupContext) -> None:
    """Give the import the binder that decides its file's secret names in its organization."""
    id_mapper.secret_binder = SecretDeclarationBinder.for_import(
        org_id=context.organization_id,
        user=context.user,
        effective_permissions=context.effective_permissions,
        actor=context.actor,
    )


def require_marked_secrets(id_mapper: IDMapper, export_data: dict) -> None:
    """Make sure the secrets that the file's markers name exist, or are reported as missing.

    One place for every entry rather than each strategy's create: an entity the import
    reuses holds the same marker text and needs the secret as much as a created one.
    """
    id_mapper.secret_binder.require(marked_secret_names(export_entries(export_data)))
