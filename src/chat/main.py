import httpx
from application.ports import AbstractHostResolver
from bootstrap.di import get_dependencies
from bootstrap.lifespans import get_lifespans
from common.logging import configure_logging
from foundation.utils.monitoring.http_metrics import RequestMetricsMiddleware
from litestar import Litestar
from litestar.config.cors import CORSConfig
from litestar.datastructures import State
from litestar.openapi import OpenAPIConfig
from presentation.rest.controllers.internal import InternalController
from presentation.rest.controllers.operator import InboxStreamController, OperatorController
from presentation.rest.controllers.public import PublicController
from presentation.rest.controllers.server import ServerController
from presentation.rest.controllers.telegram import TelegramController
from presentation.rest.error_handlers import get_error_handlers
from settings import Settings, load_settings


def create_app(
    settings: Settings | None = None,
    *,
    django_transport: httpx.AsyncBaseTransport | None = None,
    redis_client=None,
    delivery_transport: httpx.AsyncBaseTransport | None = None,
    host_resolver: AbstractHostResolver | None = None,
    telegram_transport: httpx.AsyncBaseTransport | None = None,
    run_delivery_loop: bool = True,
) -> Litestar:
    """Build the app; tests pass fakes for Django, Redis, the desks' bots, DNS and Telegram.

    Args:
        run_delivery_loop: Push to the desks' bots on a loop of its own. Tests turn it off and
            run delivery rounds by hand (`app.state.deliverer.run_once`).
    """
    settings = settings or load_settings()
    configure_logging(settings.CHAT_LOG_LEVEL)
    return Litestar(
        debug=False,  # Litestar debug logs every 4xx as ERROR and leaks tracebacks; the error handlers log real 500s
        route_handlers=[
            InboxStreamController,
            InternalController,
            OperatorController,
            PublicController,
            ServerController,
            TelegramController,
        ],
        middleware=[RequestMetricsMiddleware],
        on_startup=get_lifespans("on_startup"),
        on_shutdown=get_lifespans("on_shutdown"),
        dependencies=get_dependencies(),
        exception_handlers=get_error_handlers(),
        # Preflight cannot know the binding (the public key is in the body); the handlers
        # enforce allowed_origins on the real request. Tokens are bearer headers, not cookies.
        cors_config=CORSConfig(
            allow_origins=["*"],
            allow_methods=["GET", "POST", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "X-Organization-Id", "Last-Event-ID"],
        ),
        state=State(
            {
                "settings": settings,
                "django_transport": django_transport,
                "redis": redis_client,
                "delivery_transport": delivery_transport,
                "host_resolver": host_resolver,
                "telegram_transport": telegram_transport,
                "run_delivery_loop": run_delivery_loop,
            }
        ),
        openapi_config=OpenAPIConfig(title="Chat API", version="1.1.0", path="/chat/schema"),
    )


app = create_app()
