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
from app.services.tunnel_config_listener import TunnelConfigListener
from app.services.tunnel_registry import TunnelRegistry

# Kept short: Docker kills the container 10s after SIGTERM by default, and uvicorn drains
# connections before this budget (listener stop plus tunnel unregistering) starts.
TUNNEL_SHUTDOWN_TIMEOUT_SECONDS = 8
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

    tunnel_registry = TunnelRegistry(app.state.cryptographer)
    app.state.tunnel_registry = tunnel_registry

    # The listener requests the initial config set itself, and again after every reconnect.
    tunnel_config_listener = TunnelConfigListener(redis_service, tunnel_registry)
    app.state.tunnel_config_listener = tunnel_config_listener
    redis_listener_task = asyncio.create_task(tunnel_config_listener.run())

    yield

    logger.info("Application shutting down...")

    # One deadline covers stopping the listener and unregistering the tunnels: a register()
    # the listener was in the middle of disconnects its new tunnel before it stops, which
    # can take as long as a tunnel disconnect. The listener stops first so it starts no
    # new registrations.
    try:
        async with asyncio.timeout(TUNNEL_SHUTDOWN_TIMEOUT_SECONDS):
            redis_listener_task.cancel()
            # wait() rather than awaiting the task: the task's own CancelledError must not
            # be mistaken for this deadline or for an external cancellation.
            await asyncio.wait([redis_listener_task])
            await tunnel_registry.unregister_all()
    except TimeoutError:
        logger.warning(
            "Listener and tunnels still stopping after {}s; continuing shutdown.",
            TUNNEL_SHUTDOWN_TIMEOUT_SECONDS,
        )

    await close_redis_connection()
    logger.info("Cleanup complete.")


def create_app() -> FastAPI:
    """
    Factory function to create and configure the FastAPI app.
    """
    app = FastAPI(title="WebhookService", lifespan=lifespan)
    # The one cryptographer for transport-sealed secrets: the webhook route reads it from
    # here, and the startup hands it to the tunnel registry.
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
