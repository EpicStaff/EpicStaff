"""The metrics this service reports on /metrics, beyond the process metrics of prometheus_client."""

from prometheus_client import Gauge

# Wire contract with src/monitoring/grafana: keep the names equal in every service.
OPEN_STREAMS = Gauge(
    "epicstaff_open_streams", "Streams this process holds open to clients, by kind.", ["kind"]
)
