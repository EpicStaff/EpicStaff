"""The HTTP requests a service answers, as Prometheus metrics."""

import time

from prometheus_client import Counter, Gauge, Histogram

# Wire contract with src/monitoring/grafana and src/monitoring/prometheus: keep the names.
HTTP_REQUESTS = Counter(
    "epicstaff_http_requests", "HTTP requests answered.", ["method", "status_code"]
)
HTTP_REQUEST_DURATION = Histogram(
    "epicstaff_http_request_duration_seconds",
    "Time from a request's arrival to the start of its response.",
    ["method"],
)
HTTP_REQUESTS_IN_PROGRESS = Gauge(
    "epicstaff_http_requests_in_progress",
    "HTTP requests that arrived and have no response yet.",
    ["method"],
)

KNOWN_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
# A client may send any method name, and each new label value is a new series kept in memory.
OTHER_METHOD = "OTHER"
STATUS_WITHOUT_RESPONSE = 500


class RequestMetricsMiddleware:
    """Count each HTTP request, time it and track how many are in progress.

    A request is in progress, and its time runs, until its response starts: a streamed
    response (SSE) would otherwise look like one request that never ends. A request whose
    handler fails before any response counts as status 500, which is what the server then
    answers. Anything but HTTP (a websocket, the lifespan) passes through uncounted, and so
    does a request whose path starts with one of `excluded_path_prefixes`.

    A plain ASGI middleware, so the same class serves Litestar and FastAPI.
    """

    def __init__(self, app, excluded_path_prefixes: tuple[str, ...] = ()):
        self.app = app
        self.excluded_path_prefixes = excluded_path_prefixes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"].startswith(self.excluded_path_prefixes):
            await self.app(scope, receive, send)
            return
        method = scope["method"] if scope["method"] in KNOWN_METHODS else OTHER_METHOD
        in_progress = HTTP_REQUESTS_IN_PROGRESS.labels(method)
        started = time.perf_counter()
        response_started = False

        def record(status_code: int) -> None:
            nonlocal response_started
            response_started = True
            in_progress.dec()
            HTTP_REQUEST_DURATION.labels(method).observe(time.perf_counter() - started)
            HTTP_REQUESTS.labels(method, str(status_code)).inc()

        async def send_and_record(message):
            if message["type"] == "http.response.start" and not response_started:
                record(message["status"])
            await send(message)

        in_progress.inc()
        try:
            await self.app(scope, receive, send_and_record)
        finally:
            if not response_started:
                record(STATUS_WITHOUT_RESPONSE)
