"""Run two saves at once, the second meeting the first before it commits.

Real threads, each with its own database connection: use it from a test marked
`django_db(transaction=True)`.
"""

import threading
import time

from django.db import connection, transaction

WAIT_SECONDS = 10


def second_save_meets_the_first_uncommitted(first, second):
    """Run `first` in a transaction kept open until `second` waits on a lock, then commit it.

    `second` starts once `first` has written, so whatever it reads before waiting is the
    state before `first`. Returns both results; an exception in either is raised here.
    """
    results, errors = {}, []
    first_written, release_first = threading.Event(), threading.Event()
    second_backend = []

    def run_first():
        try:
            with transaction.atomic():
                results["first"] = first()
                first_written.set()
                release_first.wait(WAIT_SECONDS)
        except Exception as error:  # noqa: BLE001 - re-raised on the test's thread
            errors.append(error)
        finally:
            first_written.set()
            connection.close()

    def run_second():
        try:
            first_written.wait(WAIT_SECONDS)
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                second_backend.append(cursor.fetchone()[0])
            results["second"] = second()
        except Exception as error:  # noqa: BLE001 - re-raised on the test's thread
            errors.append(error)
        finally:
            second_backend.append(None)
            connection.close()

    first_thread = threading.Thread(target=run_first)
    second_thread = threading.Thread(target=run_second)
    first_thread.start()
    second_thread.start()
    deadline = time.monotonic() + WAIT_SECONDS
    while second_thread.is_alive() and time.monotonic() < deadline:
        if second_backend and second_backend[0] is not None and _waits_on_a_lock(
            second_backend[0]
        ):
            break
        time.sleep(0.02)
    release_first.set()
    first_thread.join(WAIT_SECONDS)
    second_thread.join(WAIT_SECONDS)
    if errors:
        raise errors[0]
    return results["first"], results["second"]


def _waits_on_a_lock(backend_pid: int) -> bool:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s", [backend_pid]
        )
        row = cursor.fetchone()
    return row is not None and row[0] == "Lock"
