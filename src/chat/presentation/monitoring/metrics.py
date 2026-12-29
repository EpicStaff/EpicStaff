"""The metrics this service reports on /metrics, beyond the process metrics of prometheus_client."""

from prometheus_client import REGISTRY, Counter, Gauge, Histogram

from presentation.monitoring.container import ContainerCollector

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
OPEN_STREAMS = Gauge(
    "epicstaff_open_streams", "Streams this process holds open to clients, by kind.", ["kind"]
)

SERVICE_HEALTHY = Gauge(
    "epicstaff_service_healthy", "1 while the service reports itself healthy on /health, else 0."
)

REGISTRY.register(ContainerCollector())
