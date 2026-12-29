"""The metrics this service reports on /metrics, beyond the process metrics of prometheus_client."""

from presentation.monitoring.container import ContainerCollector
from prometheus_client import REGISTRY, Counter, Gauge, Histogram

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
INDEXING_IN_PROGRESS = Gauge(
    "epicstaff_knowledge_indexing_in_progress",
    "Index runs in progress, by RAG strategy.",
    ["strategy"],
)
INDEXING_FINISHED = Counter(
    "epicstaff_knowledge_indexing_finished",
    "Index runs that ended, by RAG strategy and outcome.",
    ["strategy", "outcome"],
)
# A run takes from seconds (a few short documents) to an hour (a graph index).
INDEXING_DURATION = Histogram(
    "epicstaff_knowledge_indexing_duration_seconds",
    "Time an index run took.",
    ["strategy"],
    buckets=(1, 5, 15, 30, 60, 120, 300, 600, 1800, 3600),
)

SERVICE_HEALTHY = Gauge(
    "epicstaff_service_healthy", "1 while the service reports itself healthy on /health, else 0."
)

REGISTRY.register(ContainerCollector())
