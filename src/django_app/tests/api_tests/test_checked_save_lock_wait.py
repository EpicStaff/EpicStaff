"""How long a permission-checked save waits for its organization's lock, and what runs under it.

A save that runs a machine file ceiling or secret Use check takes its organization's lock
first. It waits a bounded time for a save holding it, then answers 409 without writing.
The lock does not change how long the rest of the transaction waits for row locks. A
recycle-bin restore asks its checks while it holds the lock.
"""

import threading

import pytest
from django.db import connection, transaction
from rest_framework import status

from tables.models import Graph, PythonCode
from tables.models.graph_models import PythonNode
from tables.services import checked_save_locks
from tables.services.checked_save_locks import lock_org_checked_saves
from tables.services.recycle_bin import bulk_service
from tables.views import recycle_bin_mixins
from tests.entity_permission_fixtures import client_of
from tests.error_envelope import error_codes, error_text
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

WAIT_SECONDS = 10
FLOWS_URL = "/api/graphs/"


@pytest.fixture
def admin_client(admin_acme, acme):
    return client_of(admin_acme, acme)


@pytest.fixture
def org_lock_held_elsewhere():
    """Hold an organization's checked-save lock on another connection until the test ends."""
    held, release = threading.Event(), threading.Event()
    threads = []

    def hold(org_id: int) -> None:
        def run():
            try:
                with transaction.atomic():
                    lock_org_checked_saves(org_id)
                    held.set()
                    release.wait(WAIT_SECONDS)
            finally:
                held.set()
                connection.close()

        thread = threading.Thread(target=run)
        threads.append(thread)
        thread.start()
        assert held.wait(WAIT_SECONDS)

    yield hold
    release.set()
    for thread in threads:
        thread.join(WAIT_SECONDS)


@pytest.mark.django_db
def test_a_save_waiting_past_the_limit_answers_409_and_writes_nothing(
    admin_client, acme, org_lock_held_elsewhere, monkeypatch
):
    monkeypatch.setattr(checked_save_locks, "_LOCK_WAIT_LIMIT", "200ms")
    flow = Graph.objects.create(name="Busy flow", org=acme)
    node = PythonNode.objects.create(
        graph=flow,
        node_name="code",
        python_code=PythonCode.objects.create(code="def main(): return 1", entrypoint="main"),
    )
    org_lock_held_elsewhere(acme.id)

    response = admin_client.patch(
        f"/api/pythonnodes/{node.pk}/", {"node_name": "renamed"}, format="json"
    )

    assert response.status_code == status.HTTP_409_CONFLICT, response.content
    assert error_codes(response.json())[0] == "org_save_in_progress"
    assert error_text(response.json()) == (
        "Another save in this organization is in progress. Try again in a moment."
    )
    node.refresh_from_db()
    assert node.node_name == "code"


@pytest.mark.django_db
def test_the_rest_of_the_transaction_keeps_the_servers_lock_timeout(acme):
    def lock_timeout():
        with connection.cursor() as cursor:
            cursor.execute("SHOW lock_timeout")
            return cursor.fetchone()[0]

    with transaction.atomic():
        before = lock_timeout()
        lock_org_checked_saves(acme.id)

        assert lock_timeout() == before


def _holds_the_org_lock(org_id: int) -> bool:
    namespace_as_oid = checked_save_locks._CHECKED_SAVES_LOCK_NAMESPACE & 0xFFFFFFFF
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory'"
            " AND pid = pg_backend_pid() AND granted AND classid = %s AND objid = %s"
            " AND objsubid = 2)",
            [namespace_as_oid, org_id],
        )
        return cursor.fetchone()[0]


@pytest.fixture
def restore_checks_seen_under_the_lock(monkeypatch):
    """Whether the org lock was held each time the restore checks ran, in call order."""
    seen = []
    ask = bulk_service._assert_user_may_restore

    def ask_and_note(resource, user, org_id, root):
        seen.append(_holds_the_org_lock(org_id))
        ask(resource, user, org_id, root)

    monkeypatch.setattr(bulk_service, "_assert_user_may_restore", ask_and_note)
    monkeypatch.setattr(recycle_bin_mixins, "_assert_user_may_restore", ask_and_note)
    return seen


# One restore per test: a lock taken in a test's transaction is held until the test ends.
@pytest.mark.django_db
@pytest.mark.parametrize("restore_path", ["single", "bulk"])
def test_a_restore_asks_its_checks_under_the_org_lock(
    restore_path, admin_client, acme, restore_checks_seen_under_the_lock
):
    flow = Graph.objects.create(org=acme, name="Comeback")
    flow.delete()

    if restore_path == "single":
        response = admin_client.post(f"{FLOWS_URL}{flow.pk}/restore/")
    else:
        response = admin_client.post(
            f"{FLOWS_URL}recycle-bin/restore/", {"ids": [flow.pk]}, format="json"
        )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert restore_checks_seen_under_the_lock == [True]


@pytest.mark.django_db(transaction=True)
def test_a_bulk_restore_stops_at_the_first_lock_wait_and_fails_every_item_left(
    admin_client, acme, org_lock_held_elsewhere, monkeypatch
):
    """Flows "One", "Two" and "Three" are binned; another save holds the org lock past the limit."""
    monkeypatch.setattr(checked_save_locks, "_LOCK_WAIT_LIMIT", "200ms")
    waits = []
    lock = bulk_service.lock_org_checked_saves

    def lock_and_count(org_id):
        waits.append(org_id)
        lock(org_id)

    monkeypatch.setattr(bulk_service, "lock_org_checked_saves", lock_and_count)
    flows = [Graph.objects.create(org=acme, name=name) for name in ("One", "Two", "Three")]
    for flow in flows:
        flow.delete()
    org_lock_held_elsewhere(acme.pk)

    response = admin_client.post(
        f"{FLOWS_URL}recycle-bin/restore/", {"ids": [flow.pk for flow in flows]}, format="json"
    )

    assert len(waits) == 1
    body = response.json()
    assert sorted(failure["name"] for failure in body["failed"]) == ["One", "Three", "Two"]
    assert body["restored"] == []
    assert Graph.objects.filter(pk__in=[flow.pk for flow in flows]).count() == 0
