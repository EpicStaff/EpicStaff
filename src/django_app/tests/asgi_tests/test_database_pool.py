"""django_app's Postgres connection pool: a connection Postgres dropped is not lent out."""

import psycopg
import pytest
from django.db import DEFAULT_DB_ALIAS, connection, connections


def _backend_pid() -> int:
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_backend_pid()")
        return cursor.fetchone()[0]


@pytest.fixture
def single_connection_pool():
    """Give this test a pool of its own that holds one connection.

    With one connection, the query after it is dropped can only be handed that same
    connection; a larger pool might lend a healthy idle one and prove nothing.
    """
    connection.close()
    pools = type(connections[DEFAULT_DB_ALIAS])._connection_pools
    session_pool = pools.pop(DEFAULT_DB_ALIAS, None)
    database = connection.settings_dict
    session_options = database["OPTIONS"]
    database["OPTIONS"] = {
        **session_options,
        "pool": {**session_options["pool"], "min_size": 1, "max_size": 1},
    }
    yield
    connection.close()
    database["OPTIONS"] = session_options
    test_pool = pools.pop(DEFAULT_DB_ALIAS, None)
    if test_pool is not None:
        test_pool.close()
    if session_pool is not None:
        pools[DEFAULT_DB_ALIAS] = session_pool


# transaction=True: inside a test transaction Django never hands the connection back.
@pytest.mark.django_db(transaction=True)
def test_a_connection_postgres_dropped_while_pooled_is_replaced_before_a_query(
    single_connection_pool,
):
    dropped_pid = _backend_pid()
    # Back to the pool, idle, as between two requests.
    connection.close()
    database = connection.settings_dict

    # As after a Postgres restart or an idle-connection timeout.
    with psycopg.connect(
        host=database["HOST"],
        port=database["PORT"],
        user=database["USER"],
        password=database["PASSWORD"],
        dbname=database["NAME"],
        autocommit=True,
    ) as admin:
        (terminated,) = admin.execute(
            "SELECT pg_terminate_backend(%s, 5000)", [dropped_pid]
        ).fetchone()
    assert terminated is True

    assert _backend_pid() != dropped_pid
