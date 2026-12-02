from loguru import logger

from app.providers.tunnels.base import AbstractTunnelProvider


class DirectTunnel(AbstractTunnelProvider):
    """
    No tunnel at all: callers reach this server on its own public address, through nginx.

    Nothing is opened and no URL is published. The address is deployment configuration that
    Django reads itself (WEBHOOK_PUBLIC_BASE_URL), so it can show and validate a webhook's
    URL without this service running. Registering the config is still what makes the
    webhook's path resolve here.
    """

    async def connect(self):
        logger.info("DirectTunnel active")
        self._is_running = True

    async def disconnect(self):
        logger.info("DirectTunnel disconnected")
        self._is_running = False
