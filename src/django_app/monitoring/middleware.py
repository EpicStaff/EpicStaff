import time

from asgiref.sync import markcoroutinefunction
from foundation.utils.monitoring.http_metrics import (
    HTTP_REQUEST_DURATION,
    HTTP_REQUESTS,
    HTTP_REQUESTS_IN_PROGRESS,
)

from monitoring.paths import MONITORING_PATHS

KNOWN_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
# A client may send any method name, and each new label value is a new series kept in memory.
OTHER_METHOD = "OTHER"


class RequestMetricsMiddleware:
    """Count each HTTP request, time it and track how many are in progress.

    The monitoring routes themselves are left out: Prometheus scrapes every web server
    every few seconds, and those requests would drown the real traffic.

    It sits right before RequestAdmissionMiddleware, so a request is in progress while
    it waits for a slot too, and its time includes that wait. A streamed response (SSE)
    counts until it starts, not while it streams.

    Async only, like RequestAdmissionMiddleware below it: a dual-capable middleware
    would run in sync mode here.
    """

    async_capable = True
    sync_capable = False

    def __init__(self, get_response):
        self.get_response = get_response
        markcoroutinefunction(self)

    async def __call__(self, request):
        if request.path in MONITORING_PATHS:
            return await self.get_response(request)
        method = request.method if request.method in KNOWN_METHODS else OTHER_METHOD
        in_progress = HTTP_REQUESTS_IN_PROGRESS.labels(method)
        in_progress.inc()
        started = time.perf_counter()
        try:
            response = await self.get_response(request)
        finally:
            in_progress.dec()
            HTTP_REQUEST_DURATION.labels(method).observe(time.perf_counter() - started)
        HTTP_REQUESTS.labels(method, str(response.status_code)).inc()
        return response
