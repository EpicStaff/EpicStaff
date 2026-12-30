"""The metrics this service reports on /metrics, beyond the process metrics of prometheus_client."""

from prometheus_client import Counter, Gauge, Histogram

# Wire contract with src/monitoring/grafana: keep the names equal in every service.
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
