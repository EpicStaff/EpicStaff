from common.bootstrap.logging import configure_logging
from foundation.utils.litestar import di, error_handler, lifespan
from foundation.utils.monitoring.http_metrics import RequestMetricsMiddleware
from litestar import Litestar
from litestar.middleware import DefineMiddleware
from litestar.openapi.config import OpenAPIConfig
from litestar.openapi.plugins import (
    RapidocRenderPlugin,
    ScalarRenderPlugin,
    StoplightRenderPlugin,
    SwaggerRenderPlugin,
)

import manager.bootstrap
import manager.bootstrap.runtime  # noqa: F401  registers the manager's runtime (queues + runners)
from manager import settings
from manager.bootstrap.source_build_sandbox import isolate_source_builds
from manager.presentation.rest import controllers
from manager.presentation.rest.worker_controller import WorkerController

configure_logging()
# Before Litestar(): it starts a thread, and the capability drop needs to be the only one.
isolate_source_builds()

app = Litestar(
    debug=settings.DEBUG,
    route_handlers=[
        controllers.VenvController,
        controllers.ExecutionController,
        controllers.CustomLibraryController,
        controllers.WheelController,
        WorkerController,
    ],
    # The worker's own routes are left out: its long poll for a job waits up to LONG_POLL_SECONDS
    # and would stand for the sandbox's response time, and its heartbeats for its traffic. The
    # worker has metrics of its own.
    middleware=[
        DefineMiddleware(
            RequestMetricsMiddleware, excluded_path_prefixes=(f"{WorkerController.path}/",)
        )
    ],
    on_startup=lifespan.get_startups(),
    on_shutdown=lifespan.get_shutdowns(),
    dependencies=di.get_dependencies(),
    exception_handlers=error_handler.get_handlers(),
    openapi_config=OpenAPIConfig(
        title="Sandbox API",
        version="1.0.0",
        render_plugins=[
            ScalarRenderPlugin(),
            RapidocRenderPlugin(),
            StoplightRenderPlugin(),
            SwaggerRenderPlugin(),
        ],
    ),
)
