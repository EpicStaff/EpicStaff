"""The database pool of this process as a metric."""

from collections.abc import Iterator

from django.db import connection
from django.db.backends.base.base import BaseDatabaseWrapper
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector


class DatabasePoolCollector(Collector):
    """Report the connections of the database pool by state, read when Prometheus asks.

    The pool is one for the whole process, whichever thread asks. It is only ever read here,
    never built: `connection.pool` builds a pool when there is none, with the database
    settings of that moment, and keeps it. Asked before the test runner has pointed the
    settings at the test database, it would make every later query of the run go to the
    real database. A process that has not opened its pool yet reports nothing.
    """

    def __init__(self, database: BaseDatabaseWrapper = connection):
        self._database = database

    def describe(self) -> Iterator[GaugeMetricFamily]:
        """Name the metric without touching the database wrapper.

        The registry asks for the names when the collector is registered, at import time.
        """
        yield _pool_connections()
        yield _pool_max_connections()
        yield _pool_requests_waiting()

    def collect(self) -> Iterator[GaugeMetricFamily]:
        # Django keeps the pools of the PostgreSQL backend here, by database alias.
        pool = self._database._connection_pools.get(self._database.alias)
        if pool is None:
            return
        # psycopg_pool may leave a key whose value is 0 out of its stats.
        stats = pool.get_stats()
        available = stats.get("pool_available", 0)
        connections = _pool_connections()
        connections.add_metric(["in_use"], stats.get("pool_size", 0) - available)
        connections.add_metric(["available"], available)
        yield connections
        max_connections = _pool_max_connections()
        max_connections.add_metric([], stats.get("pool_max", 0))
        yield max_connections
        requests_waiting = _pool_requests_waiting()
        requests_waiting.add_metric([], stats.get("requests_waiting", 0))
        yield requests_waiting


def _pool_connections() -> GaugeMetricFamily:
    # Wire contract with src/monitoring/grafana: keep the names equal in every service.
    return GaugeMetricFamily(
        "epicstaff_django_db_pool_connections",
        "Connections of the database pool of this process, by state.",
        labels=["state"],
    )


def _pool_max_connections() -> GaugeMetricFamily:
    return GaugeMetricFamily(
        "epicstaff_django_db_pool_max_connections",
        "Connections the database pool of this process opens at most.",
    )


def _pool_requests_waiting() -> GaugeMetricFamily:
    return GaugeMetricFamily(
        "epicstaff_django_db_pool_requests_waiting",
        "Requests of this process that wait for a connection of the database pool.",
    )
