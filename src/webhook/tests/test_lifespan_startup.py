from unittest.mock import MagicMock

from loguru import logger
from redis.exceptions import ConnectionError as RedisConnectionError

from app.main import lifespan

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
