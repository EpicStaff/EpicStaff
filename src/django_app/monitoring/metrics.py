"""The metrics django_app reports on /metrics, beyond the process metrics of prometheus_client."""

from foundation.utils.monitoring.metrics import SERVICE_HEALTHY
from prometheus_client import Counter, Gauge

# Wire contract with src/monitoring/grafana: keep the names equal in every service.
REQUEST_SLOTS = Gauge(
    "epicstaff_django_request_slots",
    "Request slots of this process, the most requests it runs at once (RequestAdmissionMiddleware).",
)
REQUEST_SLOTS_IN_USE = Gauge(
    "epicstaff_django_request_slots_in_use",
    "Requests that hold a request slot of this process (RequestAdmissionMiddleware).",
)
REQUEST_SLOTS_WAITING = Gauge(
    "epicstaff_django_request_slots_waiting", "Requests that wait for a request slot."
)
REQUESTS_REFUSED = Counter(
    "epicstaff_django_requests_refused",
    "Requests answered 503 because no request slot freed up in time.",
)
OPEN_STREAMS = Gauge(
    "epicstaff_open_streams", "Streams this process holds open to clients, by kind.", ["kind"]
)

# The /health of the web servers checks nothing (monitoring.views); the monitoring server of a
# Redis worker replaces this with its own check.
SERVICE_HEALTHY.set(1)
