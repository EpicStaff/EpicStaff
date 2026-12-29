"""The metrics this service reports on /metrics, beyond the process metrics of prometheus_client."""

from prometheus_client import REGISTRY, Gauge

from monitoring.container import ContainerCollector

# Wire contract with src/monitoring/grafana: keep the names equal in every service.
SERVICE_HEALTHY = Gauge(
    "epicstaff_service_healthy",
    "1 while the service reports itself healthy on /health, else 0.",
)

REGISTRY.register(ContainerCollector())
