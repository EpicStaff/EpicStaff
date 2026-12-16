from django.apps import AppConfig


class StorageCredentialsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "storage_credentials"

    def ready(self):
        import storage_credentials.signals  # noqa: F401
