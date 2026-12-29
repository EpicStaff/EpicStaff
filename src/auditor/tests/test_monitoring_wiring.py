from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from monitoring_probe import status_of
from prometheus_client import REGISTRY

from app import main
from app.core import settings
from foundation.utils.monitoring.server import claim_port

pytestmark = pytest.mark.asyncio


def _requests_total(method: str, status_code: int) -> float:
    labels = {"method": method, "status_code": str(status_code)}
    return REGISTRY.get_sample_value("epicstaff_http_requests_total", labels) or 0


async def test_the_service_serves_monitoring_while_it_runs_and_frees_the_port_after(monkeypatch):
    # No OpenSearch or Redis: the lifespan's own collaborators are stand-ins.
    monkeypatch.setattr(main, "build_audit_repository", lambda *args, **kwargs: AsyncMock())
    monkeypatch.setattr(main, "build_redis_client", lambda settings: AsyncMock())
    monkeypatch.setattr(main, "ExportJobService", lambda redis_client: AsyncMock())
    port = settings.AUDITOR_MONITORING_PORT

    async with main.lifespan(FastAPI()):
        assert await status_of(port, "/health") == 200
        assert await status_of(port, "/metrics") == 200

    with claim_port(port, 1) as reclaimed:
        assert reclaimed.getsockname()[1] == port


async def test_the_main_port_serves_no_monitoring_route_and_counts_its_requests():
    transport = ASGITransport(app=main.create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get("/metrics")).status_code == 404
        before = _requests_total("GET", 404)

        response = await client.get("/health")

    assert response.status_code == 404
    assert _requests_total("GET", 404) == before + 1
