import uuid

from prometheus_client import REGISTRY
from tests.monitoring_probe import status_of


def _requests_total(method: str, status_code: int) -> float:
    labels = {"method": method, "status_code": str(status_code)}
    return REGISTRY.get_sample_value("epicstaff_http_requests_total", labels) or 0


async def test_the_service_answers_health_and_metrics_on_its_monitoring_port(client, settings):
    assert await status_of(settings.CHAT_MONITORING_PORT, "/health") == 200
    assert await status_of(settings.CHAT_MONITORING_PORT, "/metrics") == 200


async def test_the_main_port_serves_neither_monitoring_route(client):
    assert (await client.get("/health")).status_code == 404
    assert (await client.get("/metrics")).status_code == 404
    assert (await client.get("/chat/health")).status_code == 404


async def test_a_request_to_the_service_is_counted(client):
    path = f"/chat/public/v1/conversations/{uuid.uuid4()}"
    response = await client.get(path)
    before = _requests_total("GET", response.status_code)

    await client.get(path)

    assert _requests_total("GET", response.status_code) == before + 1
