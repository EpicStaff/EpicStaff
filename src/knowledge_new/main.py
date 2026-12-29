import settings
from bootstrap.di import get_dependencies
from bootstrap.lifespans import get_lifespans
from bootstrap.logging_setup import build_litestar_logging_config, configure_logging
from foundation.utils.monitoring.http_metrics import RequestMetricsMiddleware
from litestar import Litestar
from litestar.openapi import OpenAPIConfig
from litestar.openapi.plugins import (
    RapidocRenderPlugin,
    ScalarRenderPlugin,
    StoplightRenderPlugin,
    SwaggerRenderPlugin,
)
from presentation.rest.controllers.rag import GraphRagReadController, RagController
from presentation.rest.error_handlers import get_error_handlers

configure_logging()

app = Litestar(
    debug=settings.DEBUG,
    logging_config=build_litestar_logging_config(),
    route_handlers=[
        RagController,
        GraphRagReadController,
    ],
    middleware=[RequestMetricsMiddleware],
    on_startup=get_lifespans("on_startup"),
    on_shutdown=get_lifespans("on_shutdown"),
    dependencies=get_dependencies(),
    exception_handlers=get_error_handlers(),
    openapi_config=OpenAPIConfig(
        title="Knowledge API",
        version="1.0.0",
        render_plugins=[
            ScalarRenderPlugin(),
            RapidocRenderPlugin(),
            StoplightRenderPlugin(),
            SwaggerRenderPlugin(),
        ],
    ),
)
