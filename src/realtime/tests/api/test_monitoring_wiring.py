from unittest.mock import AsyncMock

import pytest
from api import main
from foundation.utils.monitoring.server import claim_port
from core import config
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY
from starlette.websockets import WebSocketDisconnect

from tests.monitoring_probe import status_of


def _requests_total(method: str, status_code: int) -> float:
    labels = {"method": method, "status_code": str(status_code)}
    return REGISTRY.get_sample_value("epicstaff_http_requests_total", labels) or 0


@pytest.fixture
def without_outside_services(monkeypatch):
    """Start and stop the service with stand-ins for its database, Redis and HTTP clients."""
    monkeypatch.setattr(main, "init_db", AsyncMock())
    monkeypatch.setattr(main, "redis_listener", AsyncMock())
    monkeypatch.setattr(main.pending_connection_sweeper, "run", AsyncMock())
    monkeypatch.setattr(main.redis_service, "connect", AsyncMock())
    monkeypatch.setattr(main.python_code_executor_service, "listen_for_results", AsyncMock())
    for client in (main.knowledge_client, main.django_auth_client):
        monkeypatch.setattr(client, "start", AsyncMock())
        monkeypatch.setattr(client, "stop", AsyncMock())
    monkeypatch.setattr(main.sandbox_client, "aclose", AsyncMock())


@pytest.mark.asyncio
async def test_the_service_serves_monitoring_while_it_runs_and_frees_the_port_after(
    without_outside_services,
):
    port = config.REALTIME_MONITORING_PORT

    await main.startup_event()
    try:
        assert await status_of(port, "/health") == 200
        assert await status_of(port, "/metrics") == 200
    finally:
        await main.shutdown_event()

    with claim_port(port, 1) as reclaimed:
        assert reclaimed.getsockname()[1] == port


def test_the_main_port_serves_no_monitoring_route_and_counts_its_requests():
    # No context manager: startup, which needs the database, does not run.
    client = TestClient(main.app)
    assert client.get("/metrics").status_code == 404
    before = _requests_total("GET", 404)

    response = client.get("/health")

    assert response.status_code == 404
    assert _requests_total("GET", 404) == before + 1


def test_the_old_health_websocket_is_gone():
    client = TestClient(main.app)

    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/ht"):
        pass
