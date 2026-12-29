"""The metrics this service reports on /metrics, beyond the process metrics of prometheus_client."""

from prometheus_client import REGISTRY, Counter, Gauge, Histogram

from manager.presentation.monitoring.container import ContainerCollector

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
SANDBOX_REFUSALS = Counter(
    "epicstaff_sandbox_refusals",
    "Executions the intake refused with 503, by reason.",
    ["reason"],
)
# From a fraction of a second (a free worker slot) up to the queue timeout.
SANDBOX_QUEUE_WAIT = Histogram(
    "epicstaff_sandbox_queue_wait_seconds",
    "Time an execution waited in the queue before the worker took it.",
    buckets=(0.1, 0.5, 1, 2, 5, 10, 30, 60, 120, 300),
)

SANDBOX_EXECUTIONS_FINISHED = Counter(
    "epicstaff_sandbox_executions_finished",
    "Executions that ended, by outcome: ok, error (the code failed), timed_out, failed (the "
    "sandbox failed it).",
    ["outcome"],
)
# From a fraction of a second up to the longest execution timeout.
SANDBOX_EXECUTION_DURATION = Histogram(
    "epicstaff_sandbox_execution_duration_seconds",
    "Time from the worker taking an execution to its result arriving.",
    buckets=(0.1, 0.5, 1, 2, 5, 10, 30, 60, 120, 300, 600),
)
SERVICE_HEALTHY = Gauge(
    "epicstaff_service_healthy", "1 while the service reports itself healthy on /health, else 0."
)

REGISTRY.register(ContainerCollector())
