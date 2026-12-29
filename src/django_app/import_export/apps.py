from django.apps import AppConfig


class ImportExportConfig(AppConfig):
    """Import and export: the file format, its version conversions, and the transfer jobs.

    The app that owns an entity registers its strategy and export job from its own
    `ready()`.
    """

    default_auto_field = "django.db.models.BigAutoField"
    name = "import_export"

    def ready(self):
        from rbac.governance.organization_deletion import register_participant

        # Imported for its side effect: it registers every version conversion.
        import import_export.version_conversions.convertions  # noqa: F401
        from import_export.transfer_jobs.organization_deletion import (
            TransferJobOrganizationDeletion,
        )

        register_participant(TransferJobOrganizationDeletion())
