from unittest.mock import MagicMock

from monitoring_probe import status_of
from prometheus_client import REGISTRY

from app.core.settings import settings
from app.main import lifespan
from foundation.utils.monitoring.server import claim_port
from app.services import trigger_config_listener as trigger_config_listener_module


def _requests_total(method: str, status_code: int) -> float:
    labels = {"method": method, "status_code": str(status_code)}
    return REGISTRY.get_sample_value("epicstaff_http_requests_total", labels) or 0


async def test_health_follows_the_trigger_config_listener(lifespan_dependencies, monkeypatch):
    port = settings.WEBHOOK_MONITORING_PORT

    async with lifespan(MagicMock()):
        # The listener has not been unsynced for too long yet.
        assert await status_of(port, "/health") == 200

        monkeypatch.setattr(trigger_config_listener_module, "UNHEALTHY_AFTER_UNSYNCED_SECONDS", 0)

        assert await status_of(port, "/health") == 503
        assert await status_of(port, "/metrics") == 200

    with claim_port(port, 1) as reclaimed:
        assert reclaimed.getsockname()[1] == port


async def test_the_main_port_serves_no_monitoring_route_and_no_health_route(client):
    assert (await client.get("/health")).status_code == 404
    assert (await client.get("/metrics")).status_code == 404
    assert (await client.get("/")).status_code == 404


async def test_a_request_to_the_service_is_counted(client):
    response = await client.get("/")
    before = _requests_total("GET", response.status_code)

    await client.get("/")

    assert _requests_total("GET", response.status_code) == before + 1
