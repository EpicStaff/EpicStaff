from django.core.management.base import BaseCommand
from tables.services.recycle_bin.purge_request_consumer import RecycleBinPurgeRequestConsumer


class Command(BaseCommand):
    help = (
        "Run the storage maintenance jobs manager requests through Redis: the recycle-bin "
        "purge and the incomplete-upload check"
    )

    def handle(self, *args, **kwargs):
        RecycleBinPurgeRequestConsumer.from_settings().run()
