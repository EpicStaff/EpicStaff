"""The metrics django_app reports on /metrics, beyond the process metrics of prometheus_client."""

from prometheus_client import REGISTRY, Counter, Gauge, Histogram

from monitoring.container import ContainerCollector

# Wire contract with src/monitoring/grafana: keep the names equal in every service.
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
REQUEST_SLOTS = Gauge(
    "epicstaff_django_request_slots",
    "Request slots of this process, the most requests it runs at once (RequestAdmissionMiddleware).",
)
REQUEST_SLOTS_IN_USE = Gauge(
    "epicstaff_django_request_slots_in_use",
    "Requests that hold a request slot of this process (RequestAdmissionMiddleware).",
)
REQUEST_SLOTS_WAITING = Gauge(
    "epicstaff_django_request_slots_waiting", "Requests that wait for a request slot."
)
REQUESTS_REFUSED = Counter(
    "epicstaff_django_requests_refused",
    "Requests answered 503 because no request slot freed up in time.",
)
OPEN_STREAMS = Gauge(
    "epicstaff_open_streams", "Streams this process holds open to clients, by kind.", ["kind"]
)

SERVICE_HEALTHY = Gauge(
    "epicstaff_service_healthy", "1 while the service reports itself healthy on /health, else 0."
)
# The /health of the web servers checks nothing (monitoring.views); the monitoring server of a
# Redis worker replaces this with its own check.
SERVICE_HEALTHY.set(1)

REGISTRY.register(ContainerCollector())
