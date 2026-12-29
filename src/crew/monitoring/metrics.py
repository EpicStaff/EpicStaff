"""The metrics this service reports on /metrics, beyond the process metrics of prometheus_client."""

from prometheus_client import REGISTRY, Counter, Gauge, Histogram

from monitoring.container import ContainerCollector

# Wire contract with src/monitoring/grafana: keep the names equal in every service.
SESSIONS_IN_PROGRESS = Gauge("epicstaff_sessions_in_progress", "Session runs in progress.")
SESSIONS_FINISHED = Counter(
    "epicstaff_sessions_finished",
    "Session runs that ended, by the status the run ended with.",
    ["status"],
)
# A run takes from under a second (a flow of code nodes) to hours (agents, long tools).
SESSION_DURATION = Histogram(
    "epicstaff_session_duration_seconds",
    "Time a session run took, from its start in crew to its end.",
    buckets=(1, 5, 15, 30, 60, 120, 300, 600, 1800, 3600, 7200),
)

SERVICE_HEALTHY = Gauge(
    "epicstaff_service_healthy", "1 while the service reports itself healthy on /health, else 0."
)

REGISTRY.register(ContainerCollector())
