"""The monitoring routes, exactly as Prometheus and the compose healthcheck request them."""

HEALTH_PATH = "/health"
METRICS_PATH = "/metrics"
MONITORING_PATHS = (HEALTH_PATH, METRICS_PATH)
