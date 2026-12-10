from django.apps import AppConfig


class ProxiesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "proxies"

    def ready(self):
        from rbac.governance.organization_deletion import register_participant

        from proxies.sandbox.organization_deletion import SandboxOrganizationDeletion

        # The sandbox keeps an organization's venvs and custom libraries outside this database.
        register_participant(SandboxOrganizationDeletion())
