"""The monitoring server of this process: /metrics for Prometheus, /health for the compose healthcheck.

It listens on a port of its own, which compose does not publish and nginx does not proxy.
Each worker process claims one port of the service's range, so Prometheus scrapes each
worker itself: on a port the workers share, a scrape would reach a different one every time.
"""

import asyncio
import contextlib
import socket
from collections.abc import Callable, Iterator

import uvicorn
from litestar import Litestar, Response, get
from litestar.plugins.prometheus import PrometheusController
from litestar.status_codes import HTTP_200_OK, HTTP_503_SERVICE_UNAVAILABLE
from loguru import logger

from monitoring.metrics import SERVICE_HEALTHY

__all__ = ["build_monitoring_app", "claim_port", "start_monitoring_server"]

ALL_INTERFACES = "0.0.0.0"


def claim_port(first_port: int, port_count: int) -> socket.socket:
    """Return a socket that listens on the first free port of the service's range.

    The range is `first_port` and the `port_count - 1` ports after it, one for each
    worker process.

    Raises:
        OSError: Every port of the range is taken.
    """
    for port in range(first_port, first_port + port_count):
        listening_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        # A restarted worker takes its port back at once, without waiting out old connections.
        listening_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listening_socket.bind((ALL_INTERFACES, port))
            # Listening makes the claim: two processes may both bind a port nobody listens on.
            listening_socket.listen()
        except OSError:
            listening_socket.close()
            continue
        return listening_socket
    raise OSError(f"no free port from {first_port} to {first_port + port_count - 1}")


def build_monitoring_app(is_healthy: Callable[[], bool] = lambda: True) -> Litestar:
    """Build the app that answers /metrics and /health.

    Args:
        is_healthy: The service's own state, read at every /health request. It must not
            call a database, Redis or another service: one outage would then mark every
            service unhealthy at once. Prometheus reads it too, as epicstaff_service_healthy.
    """
    SERVICE_HEALTHY.set_function(lambda: float(is_healthy()))

    @get("/health", sync_to_thread=False)
    def health() -> Response[dict[str, str]]:
        if is_healthy():
            return Response({"status": "ok"}, status_code=HTTP_200_OK)
        return Response(
            {"status": "unhealthy"}, status_code=HTTP_503_SERVICE_UNAVAILABLE
        )

    # No logging_config: Litestar would otherwise reconfigure the logging of the whole process.
    return Litestar(
        route_handlers=[PrometheusController, health],
        openapi_config=None,
        logging_config=None,
    )


class _MonitoringServer(uvicorn.Server):
    """uvicorn without its signal handlers: stopping the process stays with the service."""

    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


async def _serve(
    listening_socket: socket.socket, is_healthy: Callable[[], bool]
) -> None:
    config = uvicorn.Config(
        build_monitoring_app(is_healthy),
        access_log=False,
        log_config=None,
        log_level="warning",
        # The app has no startup or shutdown work, and a lifespan task cancelled at stop logs an error.
        lifespan="off",
    )
    server = _MonitoringServer(config)
    try:
        await server.serve(sockets=[listening_socket])
    finally:
        # Cancelled, uvicorn skips its own shutdown and would keep the port. Its shutdown also
        # waits for open connections: a scrape in flight is not worth that at stop.
        for listener in getattr(server, "servers", ()):
            listener.close()
        listening_socket.close()


def start_monitoring_server(
    first_port: int, port_count: int = 1, is_healthy: Callable[[], bool] = lambda: True
) -> asyncio.Task[None] | None:
    """Claim a port of the range and serve /metrics and /health on it in the background.

    Returns:
        The serving task, to cancel at shutdown. None when no port of the range is free:
        the service then runs without monitoring, and one error is logged.
    """
    try:
        listening_socket = claim_port(first_port, port_count)
    except OSError as error:
        logger.error(
            "Monitoring server not started, /metrics and /health are off: {}", error
        )
        return None
    return asyncio.create_task(
        _serve(listening_socket, is_healthy), name="monitoring-server"
    )
