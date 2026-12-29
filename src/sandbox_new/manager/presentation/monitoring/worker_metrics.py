"""The sandbox worker on the manager's /metrics, as its last heartbeat reported it.

The worker opens no port (it runs user code), so Prometheus cannot scrape it. It sends its
container's CPU and memory and the start of its run with every heartbeat, and the manager
reports them here.
"""

from collections.abc import Iterator

from common.contracts import WorkerHeartbeatMessage
from prometheus_client import REGISTRY, Gauge
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily, Metric
from prometheus_client.registry import Collector

__all__ = ["record_worker_heartbeat"]

# Wire contract with src/monitoring/prometheus/rules: keep the names equal.
WORKER_LAST_HEARTBEAT = Gauge(
    "epicstaff_sandbox_worker_last_heartbeat_timestamp_seconds",
    "When the sandbox worker's last heartbeat arrived.",
)


class _WorkerContainerCollector(Collector):
    """Report what the last heartbeat carried; a number it did not carry is left out."""

    def __init__(self) -> None:
        self._last_beat: WorkerHeartbeatMessage | None = None

    def record(self, beat: WorkerHeartbeatMessage) -> None:
        self._last_beat = beat

    def collect(self) -> Iterator[Metric]:
        beat = self._last_beat
        if beat is None:
            return
        yield GaugeMetricFamily(
            "epicstaff_sandbox_worker_guaranteed_slots",
            "Run slots the sandbox worker guarantees now; it may run more while it has room.",
            value=beat.guaranteed_slots,
        )
        if beat.container_cpu_seconds is not None:
            yield CounterMetricFamily(
                "epicstaff_sandbox_worker_container_cpu_seconds",
                "CPU time the sandbox worker's container has used.",
                value=beat.container_cpu_seconds,
            )
        if beat.container_memory_bytes is not None:
            yield GaugeMetricFamily(
                "epicstaff_sandbox_worker_container_memory_bytes",
                "Memory the sandbox worker's container uses now.",
                value=beat.container_memory_bytes,
            )
        if beat.container_memory_limit_bytes is not None:
            yield GaugeMetricFamily(
                "epicstaff_sandbox_worker_container_memory_limit_bytes",
                "Memory limit of the sandbox worker's container.",
                value=beat.container_memory_limit_bytes,
            )
        if beat.started_at is not None:
            yield GaugeMetricFamily(
                "epicstaff_sandbox_worker_start_time_seconds",
                "When the sandbox worker's current run started, as a Unix time.",
                value=beat.started_at,
            )


_worker_container = _WorkerContainerCollector()
REGISTRY.register(_worker_container)


def record_worker_heartbeat(beat: WorkerHeartbeatMessage) -> None:
    WORKER_LAST_HEARTBEAT.set_to_current_time()
    _worker_container.record(beat)
