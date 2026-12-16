"""Concurrency tests for UserManagementService.revoke_superadmin and
UserManagementService.set_user_active.

These tests verify the SELECT FOR UPDATE locking fix that prevents two
concurrent callers from simultaneously demoting/deactivating the last two
active superadmins, leaving the system with zero active superadmins.

The fix under test replaced an unlocked .count() with a single
select_for_update() that locks the entire active-superadmin set in pk order.
The second concurrent caller blocks on that lock, re-evaluates the set after
the first caller commits, and correctly raises LastSuperadminError.

IMPORTANT: These tests require `transaction=True` because:
  - The default django_db marker wraps tests in a rolled-back transaction,
    which makes SELECT FOR UPDATE a no-op (no real serialization).
  - Cross-thread visibility requires committed rows; transaction=True uses
    actual DB commits and truncates tables at teardown instead.
  - As a consequence, `heal_builtin_roles` (conftest autouse) re-seeds
    built-in Roles at the start of the next database test after teardown.

Requires a real Postgres backend. Do not run against SQLite.
"""

import threading
import time

import pytest
from django.contrib.auth import get_user_model
from django.db import connection

from rbac.exceptions import LastSuperadminError
from rbac.governance.users import UserManagementService

UserModel = get_user_model()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_active_superadmin(email):
    """Create an active superadmin directly (no fixtures: we need pk control)."""
    user = UserModel.objects.create_user(
        email=email,
        password="StrongPass123!",
        is_superadmin=True,
        is_active=True,
    )
    return user


def _call_in_thread(fn, results, key):
    """Run fn() in the current thread, store result or exception in results[key].
    Always closes the DB connection on exit so the test DB can be torn down.
    """
    try:
        results[key] = fn()
    except Exception as exc:  # noqa: BLE001
        results[key] = exc
    finally:
        connection.close()


def _revoke(user_id):
    return UserManagementService().revoke_superadmin(actor=None, target_user_id=user_id)


def _deactivate(user_id):
    return UserManagementService().set_user_active(
        actor=None, target_user_id=user_id, value=False
    )


def _demoted_by(operation, user):
    """True once `operation` has flipped the flag it guards on the in-memory user."""
    return not user.is_superadmin if operation is _revoke else not user.is_active


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("operation_a", "operation_b"),
    [(_revoke, _revoke), (_deactivate, _deactivate), (_revoke, _deactivate)],
    ids=["revoke-revoke", "deactivate-deactivate", "revoke-deactivate"],
)
def test_concurrent_demotions_of_the_last_two_superadmins_leave_exactly_one(
    operation_a, operation_b
):
    """Two concurrent callers each demote one of the last two active superadmins.
    Exactly one must succeed; the other must raise LastSuperadminError, leaving one
    active superadmin. An unlocked count lets both proceed and leaves zero.
    """
    sa_a = _make_active_superadmin("sa-a@example.com")
    sa_b = _make_active_superadmin("sa-b@example.com")

    # sa_a has the lower pk, so the pk-ordered FOR UPDATE locks it first. Thread A
    # holds the lock while paused in save(); Thread B blocks on the same row set.
    a_reached_save = threading.Event()
    release_a = threading.Event()

    original_save = UserModel.save

    def patched_save(self, *args, **kwargs):
        if self.pk == sa_a.pk and _demoted_by(operation_a, self):
            a_reached_save.set()
            if not release_a.wait(timeout=10):
                raise RuntimeError("Test timed out waiting for release_a signal")
        original_save(self, *args, **kwargs)

    results = {}

    def thread_a_fn():
        UserModel.save = patched_save
        try:
            return operation_a(sa_a.pk)
        finally:
            UserModel.save = original_save

    thread_a = threading.Thread(
        target=_call_in_thread, args=(thread_a_fn, results, "a")
    )
    thread_b = threading.Thread(
        target=_call_in_thread, args=(lambda: operation_b(sa_b.pk), results, "b")
    )

    thread_a.start()
    assert a_reached_save.wait(timeout=10), "Thread A did not reach the save hook within 10s"

    thread_b.start()
    # Let Thread B park in the DB lock wait queue before A commits.
    time.sleep(0.3)
    release_a.set()

    thread_a.join(timeout=15)
    thread_b.join(timeout=15)
    assert not thread_a.is_alive(), "Thread A did not finish within 15s"
    assert not thread_b.is_alive(), "Thread B did not finish within 15s"

    outcomes = [results.get("a"), results.get("b")]
    assert len([r for r in outcomes if isinstance(r, LastSuperadminError)]) == 1, outcomes
    assert len([r for r in outcomes if not isinstance(r, Exception)]) == 1, outcomes
    assert UserModel.objects.filter(is_superadmin=True, is_active=True).count() == 1


@pytest.mark.django_db(transaction=True)
def test_two_concurrent_deletes_of_the_only_two_superadmins_leave_at_least_one():
    """The exact race the design exists to close: A deletes B while B deletes A -- at most one may succeed."""
    # The losing side must raise `LastSuperadminError` specifically, not just
    # "some exception": a broad `except Exception` here would also accept a
    # Postgres deadlock abort (`OperationalError`), which is exactly the
    # wrong, unhandled-500 failure mode the locked recheck's lock ordering
    # exists to rule out (see the ordering fix in
    # `UserManagementService.delete_user`). A test that can't tell the two
    # apart can't catch a regression to unordered/reversed locking.
    a = _make_active_superadmin("a-concurrent-delete@example.com")
    b = _make_active_superadmin("b-concurrent-delete@example.com")

    results = {}

    def _delete(actor_id, target_id, target_email, key):
        try:
            UserManagementService().delete_user(
                actor=UserModel.objects.get(pk=actor_id),
                target_user_id=target_id,
                verification_phrase=f"delete-{target_email}",
            )
            results[key] = "succeeded"
        except Exception as exc:
            results[key] = exc
        finally:
            connection.close()

    t1 = threading.Thread(target=_delete, args=(a.pk, b.pk, b.email, "a_deletes_b"))
    t2 = threading.Thread(target=_delete, args=(b.pk, a.pk, a.email, "b_deletes_a"))
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)
    assert not t1.is_alive() and not t2.is_alive(), "a thread hung past the timeout"

    remaining_superadmins = UserModel.objects.filter(
        is_superadmin=True, is_active=True
    ).count()
    assert remaining_superadmins >= 1, (
        f"Both concurrent deletes reported success ({results}) but left zero "
        f"active superadmins -- the race the locked recheck exists to close."
    )

    outcomes = list(results.values())
    successes = [r for r in outcomes if r == "succeeded"]
    failures = [r for r in outcomes if r != "succeeded"]
    assert len(successes) + len(failures) == 2, f"expected 2 outcomes, got {results}"
    for failure in failures:
        assert isinstance(failure, LastSuperadminError), (
            f"the losing side must raise LastSuperadminError, not {failure!r} "
            f"({type(failure).__name__}) -- a deadlock abort (e.g. "
            f"OperationalError) means the lock ordering regressed"
        )
