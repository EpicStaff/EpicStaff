import asyncio

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from foundation.utils.monitoring.server import start_monitoring_server


async def serve_monitoring(port: int) -> None:
    """Serve /metrics and /health on `port` until cancelled.

    Raises:
        CommandError: The port is taken. The launcher then starts the command again.
    """
    serving = start_monitoring_server(port)
    if serving is None:
        raise CommandError(f"The monitoring port {port} is taken.")
    await serving


class Command(BaseCommand):
    help = "Serve /metrics for Prometheus and /health for the compose healthcheck of django_jobs"

    def handle(self, *args, **kwargs):
        asyncio.run(serve_monitoring(settings.DJANGO_JOBS_MONITORING_PORT))
