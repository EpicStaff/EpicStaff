"""The metrics every service reports on /metrics, beyond the process metrics of prometheus_client."""

from prometheus_client import REGISTRY, Gauge

from foundation.utils.monitoring.container import ContainerCollector

# Wire contract with src/monitoring/grafana and src/monitoring/prometheus: keep the names.
SERVICE_HEALTHY = Gauge(
    "epicstaff_service_healthy", "1 while the service reports itself healthy on /health, else 0."
)

# Every process that reports metrics reports its container too.
REGISTRY.register(ContainerCollector())
