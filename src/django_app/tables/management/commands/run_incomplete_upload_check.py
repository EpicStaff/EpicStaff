from django.core.management.base import BaseCommand
from tables.services.storage_service.incomplete_upload_check_consumer import (
    IncompleteUploadCheckRequestConsumer,
)


class Command(BaseCommand):
    help = (
        "Run the check of incomplete multipart uploads each time manager requests it through Redis"
    )

    def handle(self, *args, **kwargs):
        IncompleteUploadCheckRequestConsumer.from_settings().run()
