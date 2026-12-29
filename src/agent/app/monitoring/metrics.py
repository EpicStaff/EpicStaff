"""The metrics this service reports on /metrics, beyond the process metrics of prometheus_client."""

from prometheus_client import REGISTRY, Counter, Gauge, Histogram

from app.monitoring.container import ContainerCollector

# Wire contract with src/monitoring/grafana: keep the names equal in every service.
# A call is one request of the agent to its LLM; an attempt is one request sent to the
# provider, so a call that is retried twice counts three attempts.
LLM_CALLS = Counter(
    "epicstaff_llm_calls", "LLM calls that ended, by provider and outcome.", ["provider", "outcome"]
)
LLM_CALL_ATTEMPTS = Counter(
    "epicstaff_llm_call_attempts",
    "Requests sent to an LLM provider, retries included.",
    ["provider"],
)
# A call takes from under a second to minutes (a long answer, retries with their waits).
LLM_CALL_DURATION = Histogram(
    "epicstaff_llm_call_duration_seconds",
    "Time an LLM call took until its response started, retries and their waits included.",
    ["provider"],
    buckets=(0.5, 1, 2, 5, 10, 20, 30, 60, 120, 300),
)

SERVICE_HEALTHY = Gauge(
    "epicstaff_service_healthy", "1 while the service reports itself healthy on /health, else 0."
)

REGISTRY.register(ContainerCollector())
