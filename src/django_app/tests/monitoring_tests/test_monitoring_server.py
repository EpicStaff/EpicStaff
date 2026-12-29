from monitoring.server import build_monitoring_app
from prometheus_client import REGISTRY


def test_prometheus_reads_the_health_the_service_reports():
    build_monitoring_app(is_healthy=lambda: False)
    unhealthy = REGISTRY.get_sample_value("epicstaff_service_healthy")
    build_monitoring_app()

    assert unhealthy == 0
    assert REGISTRY.get_sample_value("epicstaff_service_healthy") == 1
