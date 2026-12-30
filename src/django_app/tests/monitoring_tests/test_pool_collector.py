import pytest
from monitoring.pool import DatabasePoolCollector
from prometheus_client import CollectorRegistry


class FakePool:
    def __init__(self, stats: dict[str, int]):
        self._stats = stats

    def get_stats(self) -> dict[str, int]:
        return self._stats


class FakeDatabase:
    """A database wrapper that holds its pools as Django's PostgreSQL backend does.

    Its `pool` property is what builds a pool in Django: the collector must never read it.
    """

    alias = "default"

    def __init__(self, pool: FakePool | None = None):
        self._connection_pools = {} if pool is None else {self.alias: pool}

    @property
    def pool(self):
        raise AssertionError("the collector asked Django to build the pool")


def _connections_by_state(collector: DatabasePoolCollector) -> dict[str, float]:
    return {
        sample.labels["state"]: sample.value
        for family in collector.collect()
        for sample in family.samples
        if sample.name == "epicstaff_django_db_pool_connections"
    }


def test_reports_the_connections_in_use_and_available():
    database = FakeDatabase(FakePool({"pool_size": 5, "pool_available": 3}))

    assert _connections_by_state(DatabasePoolCollector(database)) == {"in_use": 2, "available": 3}


def test_a_count_the_pool_leaves_out_is_zero():
    # psycopg_pool may leave a key whose value is 0 out of its stats.
    database = FakeDatabase(FakePool({"pool_size": 4}))

    assert _connections_by_state(DatabasePoolCollector(database)) == {"in_use": 4, "available": 0}


def _single_values(collector: DatabasePoolCollector) -> dict[str, float]:
    return {
        sample.name: sample.value
        for family in collector.collect()
        for sample in family.samples
        if not sample.labels
    }


def test_reports_the_pool_size_limit_and_the_requests_waiting_for_a_connection():
    database = FakeDatabase(
        FakePool({"pool_size": 5, "pool_available": 0, "pool_max": 5, "requests_waiting": 2})
    )

    assert _single_values(DatabasePoolCollector(database)) == {
        "epicstaff_django_db_pool_max_connections": 5,
        "epicstaff_django_db_pool_requests_waiting": 2,
    }


def test_no_request_waiting_is_zero():
    # psycopg_pool may leave a key whose value is 0 out of its stats.
    database = FakeDatabase(FakePool({"pool_size": 2, "pool_max": 4}))

    assert _single_values(DatabasePoolCollector(database))[
        "epicstaff_django_db_pool_requests_waiting"
    ] == 0


def test_a_database_with_no_pool_yet_reports_nothing_and_gets_none_built():
    # A pool built before the test runner points the settings at the test database keeps
    # the real database for the rest of the run.
    assert list(DatabasePoolCollector(FakeDatabase()).collect()) == []


def test_registering_the_collector_does_not_touch_the_database():
    # Registration happens at import time, before any test database exists.
    CollectorRegistry().register(DatabasePoolCollector(FakeDatabase()))


@pytest.mark.django_db
def test_the_connection_of_the_running_test_counts_as_in_use():
    assert _connections_by_state(DatabasePoolCollector())["in_use"] >= 1
