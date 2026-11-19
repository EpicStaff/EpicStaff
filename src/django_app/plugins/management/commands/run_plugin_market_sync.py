from django.conf import settings
from django.core.management.base import BaseCommand
from utils.logger import logger

from plugins.market.market_sync_consumer import MarketSyncConsumer


class Command(BaseCommand):
    help = (
        "Sync plugin market sources in the background as their entries arrive through Redis; "
        "exits at once while the plugin platform is off"
    )

    def handle(self, *args, **kwargs):
        if not settings.PLUGINS_ENABLED:
            logger.info("Plugin platform is off (PLUGINS_ENABLED=false): no market sync worker")
            return
        MarketSyncConsumer.from_settings().run()
