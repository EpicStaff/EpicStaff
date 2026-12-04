import asyncio

from fastapi import FastAPI
from fastapi.concurrency import asynccontextmanager
from fastapi.middleware.cors import CORSMiddleware
from foundation.cryptographer import FernetRotatedCryptographer
from loguru import logger
from redis.exceptions import RedisError

from app.controllers import webhook_routes
from app.core.settings import settings
from app.services.redis_service import close_redis_connection, get_redis_service
from app.services.sender_check import TrustedProxyResolver
from app.services.trigger_config_listener import TriggerConfigListener
from app.services.trigger_registry import TriggerRegistry

# Kept short: Docker kills the container 10s after SIGTERM by default, and uvicorn drains
# connections before this budget starts. Still needed though the listener only waits on
# Redis: closing its subscription on a dead socket can take the full socket timeout.
LISTENER_SHUTDOWN_TIMEOUT_SECONDS = 8
# The Redis hash where tunnels that had a public URL of their own once published it for
# Django to read. No tunnel publishes one any more, so its entries are stale.
STALE_TUNNEL_URLS_HASH_KEY = "tunnel_urls"


@asynccontextmanager
async def lifespan(app: FastAPI):
    # --- STARTUP ---
    logger.info("Application starting up...")

    redis_service = await get_redis_service()
    # A migration cannot reach Redis, so this service deletes the stale hash on every
    # startup; once it is gone the delete does nothing. Best effort: a Redis that is not up
    # yet must not keep the service from starting, and nothing reads the hash any more, so
    # leaving it costs only memory.
    try:
        await redis_service.client.delete(STALE_TUNNEL_URLS_HASH_KEY)
    except RedisError as error:
        logger.warning(
            "Could not delete the stale Redis hash {}: {}", STALE_TUNNEL_URLS_HASH_KEY, error
        )

    trigger_registry = TriggerRegistry()
    app.state.trigger_registry = trigger_registry

    # The listener requests the initial config set itself, and again after every reconnect.
    trigger_config_listener = TriggerConfigListener(redis_service, trigger_registry)
    app.state.trigger_config_listener = trigger_config_listener
    redis_listener_task = asyncio.create_task(trigger_config_listener.run())

    yield

    logger.info("Application shutting down...")

    redis_listener_task.cancel()
    # wait() rather than awaiting the task: the task's own CancelledError must not be
    # mistaken for an external cancellation. A timeout of wait() raises nothing.
    _, still_stopping = await asyncio.wait(
        [redis_listener_task], timeout=LISTENER_SHUTDOWN_TIMEOUT_SECONDS
    )
    if still_stopping:
        logger.warning(
            "Trigger config listener still stopping after {}s; continuing shutdown.",
            LISTENER_SHUTDOWN_TIMEOUT_SECONDS,
        )

    await close_redis_connection()
    logger.info("Cleanup complete.")


def create_app() -> FastAPI:
    """
    Factory function to create and configure the FastAPI app.
    """
    app = FastAPI(title="WebhookService", lifespan=lifespan)
    # The one cryptographer for transport-sealed secrets; the webhook route reads it from here.
    app.state.cryptographer = FernetRotatedCryptographer(
        settings.SECRETS_TRANSPORT_KEY,
        settings.SECRETS_TRANSPORT_PREVIOUS_KEYS,
        hkdf_info=settings.SECRETS_TRANSPORT_HKDF_INFO.encode(),
    )
    app.state.trusted_proxy_resolver = TrustedProxyResolver(settings.WEBHOOK_TRUSTED_PROXY_HOST)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_allowed_origins_list,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(webhook_routes.router)

    return app
