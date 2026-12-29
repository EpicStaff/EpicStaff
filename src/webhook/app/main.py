import asyncio
import contextlib
from collections.abc import Mapping
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.concurrency import asynccontextmanager
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from foundation.cryptographer import FernetRotatedCryptographer
from foundation.schemas import (
    INTERNAL_ERROR_DETAIL,
    UNKNOWN_ERROR_CODE,
    ErrorDetailSchema,
    ErrorResponseSchema,
)
from foundation.utils.monitoring.http_metrics import RequestMetricsMiddleware
from foundation.utils.monitoring.server import start_monitoring_server
from loguru import logger
from redis.exceptions import RedisError
from starlette.exceptions import HTTPException as StarletteHTTPException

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


def _error_response(
    status_code: int,
    errors: list[ErrorDetailSchema],
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content=ErrorResponseSchema.for_status(status_code, errors).model_dump(mode="json"),
        headers=headers,
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Answer framework refusals and any unhandled error with foundation's error envelope."""

    @app.exception_handler(Exception)
    async def _server_error_handler(request: Request, exc: Exception) -> JSONResponse:
        # The fallback for any exception no more specific handler claims. Not logged here:
        # Starlette re-raises it after this answer, and the server logs it with its traceback.
        return _error_response(
            500, [ErrorDetailSchema(code=UNKNOWN_ERROR_CODE, detail=INTERNAL_ERROR_DETAIL)]
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_exception_handler(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        code = HTTPStatus(exc.status_code).phrase.lower().replace(" ", "_")
        return _error_response(
            exc.status_code,
            [ErrorDetailSchema(code=code, detail=exc.detail)],
            headers=exc.headers,
        )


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

    # /health follows the listener: once it has gone too long without a config set from
    # Django, the registry no longer follows Django, so rotated secrets and deleted webhooks
    # keep working and new webhooks are unknown.
    monitoring_task = start_monitoring_server(
        settings.WEBHOOK_MONITORING_PORT, is_healthy=trigger_config_listener.is_healthy
    )

    yield

    logger.info("Application shutting down...")

    if monitoring_task:
        monitoring_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await monitoring_task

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

    app.add_middleware(RequestMetricsMiddleware)

    register_exception_handlers(app)

    app.include_router(webhook_routes.router)

    return app
