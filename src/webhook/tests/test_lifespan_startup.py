from unittest.mock import MagicMock

import httpx
from loguru import logger
from monitoring_probe import status_of
from redis.exceptions import ConnectionError as RedisConnectionError
from src.shared.models import WebhookTriggerAuthData, WebhookTriggerConfigData
from transport_secrets import seal
from trigger_sets import serve

from app.core.settings import settings
from app.main import create_app, lifespan
from app.services.redis_service import get_redis_service

TRIGGER_ID = "3f6c1a9e0b2d4c8e9a7f5b1d2e3c4a6b"

# Where tunnels with a public URL of their own published it, before this service stopped
# having any. Written out rather than imported: it names data already in installations.
STALE_TUNNEL_URLS_HASH = "tunnel_urls"


async def test_startup_deletes_the_stale_tunnel_url_hash_and_keeps_other_keys(
    lifespan_dependencies, redis_service
):
    await redis_service.client.hset(
        STALE_TUNNEL_URLS_HASH, "legacy:1:hook", "https://old-tunnel.example"
    )
    await redis_service.client.set("unrelated", "kept")

    async with lifespan(MagicMock()):
        assert await redis_service.client.exists(STALE_TUNNEL_URLS_HASH) == 0

    assert await redis_service.client.get("unrelated") == "kept"


async def test_startup_goes_on_when_redis_refuses_the_cleanup(
    lifespan_dependencies, redis_service, monkeypatch
):
    async def redis_down(*keys):
        raise RedisConnectionError("Redis is down")

    monkeypatch.setattr(redis_service.client, "delete", redis_down)
    logged = []
    sink_id = logger.add(logged.append, level="WARNING", format="{message}")
    served = False
    try:
        async with lifespan(MagicMock()):
            served = True
    finally:
        logger.remove(sink_id)

    assert served
    assert any(STALE_TUNNEL_URLS_HASH in line and "Redis is down" in line for line in logged)


async def test_the_routes_use_the_registry_and_listener_startup_created(
    lifespan_dependencies, redis_service
):
    """Unsynced until a set reaches the registry the startup made, then served from it."""
    app = create_app()
    app.dependency_overrides[get_redis_service] = lambda: redis_service
    transport = httpx.ASGITransport(app=app)
    async with (
        lifespan(app),
        httpx.AsyncClient(transport=transport, base_url="http://webhook") as http_client,
    ):
        before_sync = await http_client.post(f"/webhooks/{TRIGGER_ID}/hook", json={"a": 1})
        health_status = await status_of(settings.WEBHOOK_MONITORING_PORT, "/health")
        serve(
            app.state.trigger_registry,
            WebhookTriggerConfigData(
                path="hook",
                org_id=1,
                public_id=TRIGGER_ID,
                auth=WebhookTriggerAuthData(
                    kind="webhook", header_name="EPICSTAFF_API_KEY", secret=seal("secret")
                ),
            ),
        )
        after_sync = await http_client.post(
            f"/webhooks/{TRIGGER_ID}/hook",
            json={"a": 1},
            headers={"EPICSTAFF_API_KEY": "wrong-secret"},
        )

    assert before_sync.status_code == 503
    assert health_status == 200
    # 401, not 404 or 503: the request reached the trigger the startup's registry serves.
    assert after_sync.status_code == 401
