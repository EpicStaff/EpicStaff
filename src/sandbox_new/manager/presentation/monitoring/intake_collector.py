"""The intake of the manager as metrics: what waits, what runs, and what was refused."""

from collections.abc import Iterator
from typing import Protocol

from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector

from manager.presentation.monitoring.metrics import SANDBOX_REFUSALS


class ExecutionCounts(Protocol):
    """The executions the manager has accepted, counted by where they are."""

    @property
    def queued_count(self) -> int:
        """Executions handed to the worker queue and not yet done, the running ones included."""

    @property
    def assigned_count(self) -> int:
        """Executions a worker took and has not finished: the running ones."""

    @property
    def held_count(self) -> int:
        """Executions waiting for their virtual environment to be built."""


class IntakeCollector(Collector):
    """Report the executions that wait for a worker, that run and that are held, read when
    Prometheus asks."""

    def __init__(self, counts: ExecutionCounts):
        self._counts = counts

    def collect(self) -> Iterator[GaugeMetricFamily]:
        running = self._counts.assigned_count
        # Wire contract with src/monitoring/grafana: keep the names equal in every service.
        yield GaugeMetricFamily(
            "epicstaff_sandbox_executions_queued",
            "Executions that wait in the queue for a worker slot.",
            # The queue count includes the running ones.
            value=self._counts.queued_count - running,
        )
        yield GaugeMetricFamily(
            "epicstaff_sandbox_executions_running",
            "Executions a worker took and has not finished.",
            value=running,
        )
        yield GaugeMetricFamily(
            "epicstaff_sandbox_executions_held",
            "Executions held until their virtual environment is built.",
            value=self._counts.held_count,
        )


def count_intake_refusal(reason: str) -> None:
    """Count one execution the intake gate refused; the gate is given this as its observer."""
    SANDBOX_REFUSALS.labels(reason=reason).inc()
