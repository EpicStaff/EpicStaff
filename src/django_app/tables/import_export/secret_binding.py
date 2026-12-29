"""How an import binds the code it saves to the organization's secrets.

`choose_secret_binder` is registered with `register_import_setup` from
`TablesConfig.ready()`, so every import has a binder before its first strategy runs.
"""

from import_export.hooks import ImportSetupContext
from import_export.id_mapper import IDMapper

from tables.services.secrets.declaration_binder import SecretDeclarationBinder


def choose_secret_binder(id_mapper: IDMapper, context: ImportSetupContext) -> None:
    """Give the import the binder that resolves its code's `secret_names` in its organization."""
    id_mapper.secret_binder = SecretDeclarationBinder.for_import(
        org_id=context.organization_id,
        user=context.user,
        effective_permissions=context.effective_permissions,
        actor=context.actor,
    )
